"""Honest evaluation: a rolling-origin backtest against a ladder of baselines.

Rules (evals/preregistration.yaml, written before the first run):
- at each origin, train only on jobs SHIPPED before it (their cost was known), and test
  on jobs QUOTED in the 3 months after it;
- only facts known at the quote date; the after-the-fact `notes` column is never used;
- outliers are recomputed on the training window only (a training row whose
  actual / should-cost is extreme for its family is left out of training);
- WAPE, the primary metric: sum |predicted - actual| x qty / sum actual x qty;
- paired block bootstrap over quote months for the confidence interval of each gap.
"""

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quote_desk.forge import model as cost_model
from quote_desk.forge.should_cost import Planning, add_should_cost, loaded_rate, material_cost

ORIGINS = ("2025-08-01", "2025-11-01", "2026-02-01", "2026-05-01")
HORIZON_MONTHS = 3
OUTLIER_Z = 3.5
BOOTSTRAP = 2000
MISMATCH_PENALTY = 0.5
OPTIONS = ["primary_v", "secondary_v", "phase", "winding", "k_factor", "enclosure",
           "efficiency", "size", "gauge", "finish", "nema_rating", "voltage", "circuits",
           "main_device", "bus_material", "mounting"]  # fmt: skip


def wape(pred: np.ndarray, actual: np.ndarray, qty: np.ndarray) -> float:
    return float(np.sum(np.abs(pred - actual) * qty) / np.sum(actual * qty))


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval of a proportion (Wilson score interval)."""
    if n == 0:
        return (math.nan, math.nan)
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (centre - half, centre + half)


def drop_training_outliers(train: pd.DataFrame) -> pd.DataFrame:
    """Leave out training rows whose actual / should-cost is extreme for their family."""
    ratio = np.log(train["actual_unit_cost"] / train["should_cost"])
    by = ratio.groupby(train["product_family"])
    med = by.transform("median")
    mad = by.transform(lambda r: np.median(np.abs(r - np.median(r)))) * 1.4826
    return train[(np.abs(ratio - med) / mad) <= OUTLIER_Z]


def similar_job_metal(train: pd.DataFrame, test: pd.DataFrame, plan: Planning) -> np.ndarray:
    """Baseline: the most similar past job's cost, its material moved to today's metal.

    The past job's material cost is scaled by how much ITS bill of materials costs at
    the new quote date versus at its own quote date, which moves copper, aluminum and
    steel together, with the prices known at each date.
    """
    out = []
    for _, row in test.iterrows():
        pool = train[train["product_family"] == row["product_family"]]
        d = np.zeros(len(pool))
        if row["product_family"] == "transformer":
            d += np.abs(np.log(pool["kva"].astype(float)) - math.log(float(row["kva"])))
        elif row["product_family"] == "panelboard":
            d += np.abs(np.log(pool["amps"].astype(float)) - math.log(float(row["amps"])))
        for opt in OPTIONS:
            if pd.notna(row.get(opt)):
                d += MISMATCH_PENALTY * (pool[opt].astype("string") != str(row[opt])).to_numpy()
        best = pool.iloc[int(np.argmin(d))]
        material_then = best["actual_material_cost"] / best["quantity"]
        move = material_cost(plan, best["part_number"], row["quote_date"]) / best["sc_material"]
        out.append(best["actual_unit_cost"] - material_then + material_then * move)
    return np.array(out)


@dataclass
class Fold:
    origin: str
    test: pd.DataFrame  # test rows with every method's prediction as a column
    train: pd.DataFrame  # the rows the model learned from (exposed for the leakage tests)
    review_excluded: int  # test jobs left out: their cost is in Foundation's review queue


def run_fold(history: pd.DataFrame, plan: Planning, origin: str, seed: int = 42) -> Fold:
    """Train everything on what was known at `origin`; predict the next 3 months."""
    # Jobs quoted in the first month have no earlier published price: no should-cost.
    first_month = str(plan.prices.index.min())
    history = history[history["quote_date"].astype(str).str[:7] > first_month]
    start = pd.Timestamp(origin)
    end = start + pd.DateOffset(months=HORIZON_MONTHS)
    shipped = history[pd.to_datetime(history["ship_date"]) < start]
    rate = loaded_rate(
        shipped[pd.to_datetime(shipped["ship_date"]) >= start - pd.DateOffset(months=6)], plan.hours
    )
    train = add_should_cost(shipped, plan, rate)
    train = drop_training_outliers(train)
    quoted = pd.to_datetime(history["quote_date"])
    window = history[(quoted >= start) & (quoted < end)]
    # A job whose recorded cost is in Foundation's review queue (a suspected data error,
    # e.g. a x10 typo) is not a fair label: left out and counted (preregistration amendment).
    review = window["needs_review"].astype(bool)
    test = window[~review]
    test = add_should_cost(test, plan, rate)

    model = cost_model.train(train, plan.prices, seed)
    q = cost_model.predict_costs(model, test, plan.prices)
    family_ratio = (
        (train["actual_unit_cost"] / train["should_cost"]).groupby(train["product_family"]).median()
    )
    segment_ratio = (
        (train["quoted_unit_price"] / train["actual_unit_cost"]).groupby(train["segment"]).median()
    )
    test = test.assign(
        model=q["p50"], p10=q["p10"], p90=q["p90"],
        should_cost_only=test["should_cost"],
        should_cost_ratio=test["should_cost"] * test["product_family"].map(family_ratio),
        estimator_implied=test["quoted_unit_price"] / test["segment"].map(segment_ratio),
        similar_job_metal=similar_job_metal(train, test, plan),
        origin=origin,
        month=quoted[test.index].dt.strftime("%Y-%m"),
    )  # fmt: skip
    return Fold(origin, test, train, int(review.sum()))


METHODS = (
    "model",
    "estimator_implied",
    "similar_job_metal",
    "should_cost_ratio",
    "should_cost_only",
)


def paired_gap(rows: pd.DataFrame, baseline: str, seed: int = 42) -> dict[str, float]:
    """WAPE(baseline) - WAPE(model) with a 95% CI from a block bootstrap over quote months.

    Resampling whole months keeps jobs from the same month (same prices, same shop load)
    together, so the interval is not falsely narrow.
    """
    rng = np.random.default_rng(seed)
    months = rows["month"].unique()
    groups = {m: rows[rows["month"] == m] for m in months}

    def gap(frame: pd.DataFrame) -> float:
        a, q = frame["actual_unit_cost"].to_numpy(), frame["quantity"].to_numpy()
        return wape(frame[baseline].to_numpy(), a, q) - wape(frame["model"].to_numpy(), a, q)

    draws = [
        gap(pd.concat([groups[m] for m in rng.choice(months, len(months))]))
        for _ in range(BOOTSTRAP)
    ]
    lo, hi = np.percentile(draws, [2.5, 97.5])
    return {"gap": gap(rows), "ci_low": float(lo), "ci_high": float(hi)}


def summarize(rows: pd.DataFrame) -> dict:
    """Every number the report shows, computed from the pooled test rows.

    Methods are compared on the same jobs only (paired): a job where any method has no
    prediction (e.g. a blank quoted price, so no estimator-implied cost) is left out of
    every method and counted in `n_excluded`.
    """
    all_rows = len(rows)
    rows = rows.dropna(subset=list(METHODS) + ["p10", "p90"])
    a, q = rows["actual_unit_cost"].to_numpy(), rows["quantity"].to_numpy()
    ladder = {m: wape(rows[m].to_numpy(), a, q) for m in METHODS}
    inside = (rows["actual_unit_cost"] >= rows["p10"]) & (rows["actual_unit_cost"] <= rows["p90"])
    lo, hi = wilson(int(inside.sum()), len(rows))
    per_family = {}
    for fam, part in rows.groupby("product_family"):
        ins = inside[part.index]
        flo, fhi = wilson(int(ins.sum()), len(part))
        fam_wape = wape(
            part["model"].to_numpy(),
            part["actual_unit_cost"].to_numpy(),
            part["quantity"].to_numpy(),
        )
        per_family[str(fam)] = {
            "n": len(part),
            "coverage": float(ins.mean()),
            "ci": [flo, fhi],
            "wape": fam_wape,
        }
    best_other = min(
        (m for m in METHODS if m not in ("model", "estimator_implied")), key=lambda m: ladder[m]
    )
    width = ((rows["p90"] - rows["p10"]) / rows["model"]).median()
    return {
        "n_test": len(rows),
        "n_excluded": all_rows - len(rows),
        "wape": ladder,
        "vs_estimators": paired_gap(rows, "estimator_implied"),
        "best_other_baseline": best_other,
        "vs_best_baseline": paired_gap(rows, best_other),
        "coverage": {"value": float(inside.mean()), "ci": [lo, hi], "target": cost_model.COVERAGE},
        "median_relative_width": float(width),
        "per_family": per_family,
        "per_origin": {
            o: wape(
                g["model"].to_numpy(), g["actual_unit_cost"].to_numpy(), g["quantity"].to_numpy()
            )
            for o, g in rows.groupby("origin")
        },  # fmt: skip
    }


def verdict(summary: dict) -> dict[str, bool]:
    """The pre-registered pass rules, applied as written."""
    lo, hi = summary["coverage"]["ci"]
    return {
        "beats_estimators": summary["vs_estimators"]["ci_low"] > 0,
        "beats_best_baseline": summary["vs_best_baseline"]["ci_low"] > 0,
        "coverage_ok": lo <= cost_model.COVERAGE <= hi,
    }


def backtest(
    history: pd.DataFrame, plan: Planning, origins=ORIGINS, seed: int = 42
) -> tuple[pd.DataFrame, dict]:
    folds = [run_fold(history, plan, o, seed) for o in origins]
    rows = pd.concat([f.test for f in folds], ignore_index=True)
    summary = summarize(rows)
    summary["n_review_excluded"] = sum(f.review_excluded for f in folds)
    summary["verdict"] = verdict(summary)
    return rows, summary
