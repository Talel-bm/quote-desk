"""Train the champion cost model, test it, and save it with a model card.

    uv run quote-desk forge-train      # backtest + train on everything shipped + save

A model lives in `models/<id>/`: one LightGBM file per quantile, `model.json` (feature
categories, conformal adjustments, labor rate, training data facts), `metrics.json` (the
backtest against the baselines, with the pre-registered verdict) and `model_card.md`.
`models/registry.json` names the champion the app uses. No model registry server: a
folder and a pointer are enough here (ADR 6).
"""

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import lightgbm as lgb
import pandas as pd

from quote_desk import config
from quote_desk.forge import backlog
from quote_desk.forge import backtest as bt
from quote_desk.forge import model as cost_model
from quote_desk.forge.baseline import box_volume
from quote_desk.forge.should_cost import Planning, add_should_cost, loaded_rate, planning
from quote_desk.foundation import read


def load_planning() -> Planning:
    return planning(
        read.table("items"),
        read.table("boms"),
        read.table("routings"),
        read.metal_prices(),
        read.table("purchase_orders"),
        backlog.load(read.table("jobs"), read.table("routings"), read.table("work_centers")),
    )


def git_sha() -> str:
    """The code's commit: from git, else from the VERSION file the Space upload writes."""
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=config.ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        version = config.ROOT / "VERSION"
        return version.read_text(encoding="utf-8").strip() if version.exists() else "nogit"


def training_rows(history: pd.DataFrame, plan: Planning, as_of: str) -> tuple[pd.DataFrame, float]:
    """Jobs shipped before `as_of` (their cost is known), with should-cost, outliers out."""
    first = str(plan.prices.index.min())
    history = history[history["quote_date"].astype(str).str[:7] > first]
    shipped = history[pd.to_datetime(history["ship_date"]) < pd.Timestamp(as_of)]
    recent = shipped[
        pd.to_datetime(shipped["ship_date"]) >= pd.Timestamp(as_of) - pd.DateOffset(months=6)
    ]
    rate = loaded_rate(recent, plan.hours)
    return bt.drop_training_outliers(add_should_cost(shipped, plan, rate)), rate


def training_facts(
    rows: pd.DataFrame, history: pd.DataFrame, plan: Planning, as_of: str, rate: float
) -> dict:
    """What the model was trained on, and the box of requests it may be trusted for."""
    first = str(plan.prices.index.min())
    priced = history[history["quote_date"].astype(str).str[:7] > first]
    shipped = int((pd.to_datetime(priced["ship_date"]) < pd.Timestamp(as_of)).sum())
    volume = rows["size"].dropna().map(box_volume)
    return {
        "as_of": as_of,
        "rows": len(rows),
        "dropped_outliers": shipped - len(rows),  # after the same first-month filter (audit B3)
        "loaded_rate": rate,
        "git": git_sha(),
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "kva_range": [float(rows["kva"].min()), float(rows["kva"].max())],
        "volume_range": [float(volume.min()), float(volume.max())],
        "max_quantity": int(rows["quantity"].max()),
    }


def model_card(model_id: str, summary: dict, facts: dict) -> str:
    w, v, cov = summary["wape"], summary["verdict"], summary["coverage"]
    pct = lambda x: f"{100 * x:.1f}%"  # noqa: E731
    ladder = "\n".join(f"| {name} | {pct(w[name])} |" for name in sorted(w, key=w.get))
    families = "\n".join(
        f"| {fam} | {f['n']} | {pct(f['wape'])} | {pct(f['coverage'])} ({pct(f['ci'][0])}-{pct(f['ci'][1])}) |"
        for fam, f in summary["per_family"].items()
    )
    gap = summary["vs_estimators"]
    return f"""# Model card: {model_id}

**What it does.** Estimates the unit cost of a catalog configuration as a range: P10,
P50 and P90 of the actual cost. It predicts the ratio actual / should-cost, where
should-cost is the ERP bill of materials at the metal prices known on the quote date plus
routing hours at a loaded labor rate (${facts["loaded_rate"]:.2f}/h).

**Trained on** {facts["rows"]} won jobs shipped before {facts["as_of"]} (Foundation's
cleaned cost history; {facts["dropped_outliers"]} extreme rows left out of training).
Synthetic dev world, seed 42. Code {facts["git"]}.

**Intended use.** A draft cost for an estimator to review. Never prices on its own; a
person approves every quote (authority policy).

## Evidence (Measured, dev world)
Rolling-origin backtest, origins {", ".join(bt.ORIGINS)}; each trains only on jobs
shipped before the origin and tests on the next 3 months of quotes ({summary["n_test"]}
jobs; {summary["n_excluded"]} left out because a method had no prediction, and
{summary.get("n_review_excluded", 0)} because their recorded cost is in Foundation's review queue). Pass
rules were committed before the run (`evals/preregistration.yaml`, one dated amendment).

| Method | WAPE |
|---|---|
{ladder}

- Beats the estimators' implied cost by {pct(gap["gap"])} WAPE (95% CI
  {pct(gap["ci_low"])} to {pct(gap["ci_high"])}): **{"pass" if v["beats_estimators"] else "fail"}**.
- Beats the best other baseline ({summary["best_other_baseline"]}) by
  {pct(summary["vs_best_baseline"]["gap"])} (95% CI {pct(summary["vs_best_baseline"]["ci_low"])}
  to {pct(summary["vs_best_baseline"]["ci_high"])}): **{"pass" if v["beats_best_baseline"] else "fail"}**.
- 80% range held {pct(cov["value"])} of actual costs (95% CI {pct(cov["ci"][0])} to
  {pct(cov["ci"][1])}): **{"pass" if v["coverage_ok"] else "fail"}**. Median width: {pct(summary["median_relative_width"])} of P50.

| Family | Jobs | WAPE | 80% range coverage (95% CI) |
|---|---|---|---|
{families}

Per-family coverage is reported with no pass rule (decided before the first run; SPEC
Step 6 had asked for one). How close this gets to the generator's own oracles is in
`quote-desk forge-oracle` (evals only).

## Limits
- Synthetic data whose generator the author wrote; the model never sees its formulas
  (import rule checked in CI), but the limitation stays. No sealed test world yet.
- Catalog configurations only: a request is mapped to the closest catalog item's bill of
  materials; requests far outside the history are routed to an estimator.
- The range is calibrated on average and per family, not per configuration.
- Won jobs only: lost quotes have no actual cost, so cheap-looking estimates may be
  biased low (winner's curse).
"""


def train_and_save(as_of: str = config.AS_OF, root: Path | None = None) -> Path:
    """Backtest, train on everything shipped before `as_of`, save, make it the champion."""
    root = root or config.MODELS_DIR
    plan = load_planning()
    history = read.cost_history()
    _, summary = bt.backtest(history, plan)
    rows, rate = training_rows(history, plan, as_of)
    model = cost_model.train(rows, plan.prices)
    model_id = f"cost-{as_of}-{git_sha()}"
    folder = root / model_id
    folder.mkdir(parents=True, exist_ok=True)
    for q, booster in model.boosters.items():
        booster.save_model(str(folder / f"q{int(q * 100):02d}.txt"))
    facts = training_facts(rows, history, plan, as_of, rate)
    meta = {"categories": model.categories, "adjust": model.adjust,
            "calibration_rows": model.calibration_rows, "facts": facts}  # fmt: skip
    (folder / "model.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (folder / "metrics.json").write_text(
        json.dumps(summary, indent=2, default=float), encoding="utf-8"
    )
    (folder / "model_card.md").write_text(model_card(model_id, summary, facts), encoding="utf-8")
    (root / "registry.json").write_text(
        json.dumps({"champion": model_id}, indent=2), encoding="utf-8"
    )
    return folder


def load_champion(root: Path | None = None) -> tuple[cost_model.CostModel, dict, dict] | None:
    """The champion model, its metadata and its metrics; None if none is trained yet."""
    root = root or config.MODELS_DIR
    registry = root / "registry.json"
    if not registry.exists():
        return None
    folder = root / json.loads(registry.read_text(encoding="utf-8"))["champion"]
    meta = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    boosters = {q: lgb.Booster(model_file=str(folder / f"q{int(q * 100):02d}.txt"))
                for q in cost_model.QUANTILES}  # fmt: skip
    model = cost_model.CostModel(
        boosters, meta["categories"], meta["adjust"], meta["calibration_rows"]
    )
    metrics = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
    return model, meta | {"model_id": folder.name}, metrics
