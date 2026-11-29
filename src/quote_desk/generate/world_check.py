"""Generator eval for Step 4b: do suppliers, purchase orders and the shop look real?

    uv run quote-desk check-world            # seeds 42, 7 and 2026 (pre-registered)

Pass rules are in `evals/preregistration.yaml` (world_4b), written before the first run:
- supplier on-time (outside the planted disruption) within 80-95%;
- transformers take longer from order to ship than enclosures;
- lead time is learnable from what the ERP knows at order time: LightGBM with backlog
  features beats the family median by at least 20% MAE;
- invariants hold on every row.
Everything else is reported, not judged. The truth tables are read only to drop the
disruption lines and to check invariants the ERP cannot show.
Writes `evals/results/world_check.json`.
"""

import json

import lightgbm as lgb
import numpy as np
import pandas as pd

from quote_desk import config
from quote_desk.generate import synth_erp

SEEDS = (42, 7, 2026)
ON_TIME_BAND = (0.80, 0.95)
LEARNABILITY_GAIN = 0.20  # LightGBM MAE at least 20% below the family median
SPLIT = "2025-11-01"
RESULT = config.ROOT / "evals" / "results" / "world_check.json"


# --- Suppliers ------------------------------------------------------------------
def on_time(tables: dict, truth: dict) -> dict:
    """Share of received PO lines in by the ORIGINAL promised date, disruption excluded."""
    po = tables["purchase_orders"].merge(truth["po_truth"], on="po_number")
    received = po.dropna(subset=["received_date"])
    normal = received[received["slip_cause"] != "disruption"]
    hit = normal["received_date"] <= normal["promised_date"]
    per_supplier = {
        sid: {"on_time": round(float(g.mean()), 3), "n": int(len(g))}
        for sid, g in hit.groupby(normal["supplier_id"])
    }
    late = po[po["slip_days"] > 0]
    return {
        "pooled": float(hit.mean()),
        "n": int(len(normal)),
        "per_supplier": per_supplier,
        "silent_share_of_slips": float((late["revised_date"].isna()).mean()),
        "disruption_lines": int((po["slip_cause"] == "disruption").sum()),
    }


# --- Lead time --------------------------------------------------------------------
def shipped_jobs(tables: dict) -> pd.DataFrame:
    """Won jobs that shipped, with family and order-to-ship days."""
    jobs = tables["jobs"].merge(
        tables["items"][["part_number", "product_family"]], on="part_number"
    )
    jobs = jobs[(jobs["status"] == "won") & jobs["ship_date"].notna()].copy()
    jobs["lead_days"] = (
        pd.to_datetime(jobs["ship_date"]) - pd.to_datetime(jobs["order_date"])
    ).dt.days
    return jobs


def job_hours(tables: dict) -> pd.DataFrame:
    """Standard routing hours per job and work center (per-unit hours x quantity)."""
    routings = tables["routings"]
    per_unit = routings.pivot_table(
        index="part_number", columns="work_center", values="labor_hours", aggfunc="sum"
    ).fillna(0.0)
    jobs = tables["jobs"][tables["jobs"]["status"] == "won"].set_index("job_id")
    hours = per_unit.reindex(jobs["part_number"]).to_numpy() * jobs[["quantity"]].to_numpy()
    return pd.DataFrame(hours, index=jobs.index, columns=per_unit.columns)


def backlog_at_order(tables: dict) -> pd.DataFrame:
    """For each won job: hours already booked and not yet shipped when it was ordered,
    per work center, in weeks of that work center's regular capacity.

    Uses only what the ERP knows on the order date: earlier orders, and whether they had
    shipped by then (a blank ship date means still open today).
    """
    jobs = tables["jobs"][tables["jobs"]["status"] == "won"].set_index("job_id")
    hours = job_hours(tables)
    order = pd.to_datetime(jobs["order_date"]).to_numpy()
    ship = pd.to_datetime(jobs["ship_date"]).fillna(pd.Timestamp("2200-01-01")).to_numpy()
    weekly = tables["work_centers"].set_index("wc_id")["weekly_hours"]
    h = hours.to_numpy()
    out = np.zeros_like(h)
    for i in range(len(jobs)):
        open_then = (order < order[i]) & (ship > order[i])
        out[i] = h[open_then].sum(axis=0)
    weeks = out / weekly.reindex(hours.columns).to_numpy()
    return pd.DataFrame(weeks, index=jobs.index, columns=[f"backlog_{c}" for c in hours.columns])


def longest_supplier_lead(tables: dict) -> pd.Series:
    """Per finished part: the longest standard supplier lead among its BOM components.

    A component's lead is the median of its approved suppliers' standard leads (at order
    time the supplier is not chosen yet), so "longest" is over components (audit N5)."""
    lead = tables["supplier_items"].groupby("part_number")["std_lead_days"].median()
    boms = tables["boms"].assign(lead=tables["boms"]["component_part"].map(lead))
    return boms.groupby("parent_part")["lead"].max()


def leadtime_features(tables: dict, jobs: pd.DataFrame) -> pd.DataFrame:
    """Order-time facts only: family, quantity, own hours, backlog, supplier lead."""
    hours = job_hours(tables).add_prefix("hours_")
    X = pd.concat([hours, backlog_at_order(tables)], axis=1).reindex(jobs["job_id"])
    X["quantity"] = jobs["quantity"].to_numpy()
    X["supplier_lead"] = jobs["part_number"].map(longest_supplier_lead(tables)).to_numpy()
    X["family"] = pd.Categorical(jobs["product_family"].to_numpy())
    return X.reset_index(drop=True)


def leadtime_learnability(tables: dict, seed: int) -> dict:
    """MAE of LightGBM vs the family median on lead days (train before SPLIT, test after)."""
    jobs = shipped_jobs(tables).reset_index(drop=True)
    X, y = leadtime_features(tables, jobs), jobs["lead_days"].to_numpy(float)
    train = (jobs["order_date"] < SPLIT).to_numpy()
    model = lgb.LGBMRegressor(
        n_estimators=300, learning_rate=0.05, num_leaves=15, min_child_samples=20,
        objective="l1", random_state=seed, verbose=-1,
    )  # fmt: skip
    model.fit(X[train], y[train])
    mae_model = float(np.mean(np.abs(model.predict(X[~train]) - y[~train])))
    median = jobs[train].groupby("product_family")["lead_days"].median()
    naive = jobs.loc[~train, "product_family"].map(median).to_numpy(float)
    mae_median = float(np.mean(np.abs(naive - y[~train])))
    return {
        "n_train": int(train.sum()),
        "n_test": int((~train).sum()),
        "mae_lightgbm": mae_model,
        "mae_family_median": mae_median,
        "gain": 1 - mae_model / mae_median,
    }


# --- Invariants and context -------------------------------------------------------
def invariants(tables: dict, truth: dict) -> dict[str, bool]:
    """Rules every row must follow (the pre-registered 100%)."""
    jobs, po = tables["jobs"], tables["purchase_orders"]
    won = jobs[jobs["status"] == "won"]
    shipped = won.dropna(subset=["ship_date"])
    jt = truth["job_truth"]
    received = po.dropna(subset=["received_date"])
    return {
        "order_after_quote": bool((won["order_date"] >= won["quote_date"]).all()),
        "ship_after_order": bool((shipped["ship_date"] >= shipped["order_date"]).all()),
        # Work is booked by week: the first work week must end after the parts are in.
        "no_work_before_parts": bool(
            (
                pd.to_datetime(jt["start_week"]) + pd.Timedelta(days=4)
                >= pd.to_datetime(jt["parts_ready"])
            ).all()
        ),  # fmt: skip
        "po_ids_exist": bool(
            po["job_id"].isin(won["job_id"]).all()
            and po["supplier_id"].isin(tables["suppliers"]["supplier_id"]).all()
            and po["part_number"].isin(tables["items"]["part_number"]).all()
        ),
        "received_after_ordered": bool((received["received_date"] >= received["order_date"]).all()),
    }


def context(tables: dict, truth: dict) -> dict:
    """Reported, not judged: hit rate, losses, promises kept, shop load."""
    jobs = tables["jobs"]
    shipped = shipped_jobs(tables)
    wc = truth["wc_week"]
    wc = wc[(wc["regular_capacity"] > 0) & (wc["week_start"] <= str(synth_erp.HISTORY_END.date()))]
    load = (wc["regular_used"] + wc["overtime_used"]) / wc["regular_capacity"]
    return {
        "hit_rate": float((jobs["status"] == "won").mean()),
        "loss_making_won": float(
            (shipped["quoted_unit_price"] < shipped["actual_unit_cost"]).mean()
        ),
        "shipped_by_promise": float((shipped["ship_date"] <= shipped["promised_ship_date"]).mean()),
        "median_lead_days": shipped.groupby("product_family")["lead_days"].median().to_dict(),
        "load_mean": load.groupby(wc["wc_id"]).mean().round(3).to_dict(),
        "load_p90": load.groupby(wc["wc_id"]).quantile(0.9).round(3).to_dict(),
        "weeks_over_100pct": (load > 1).groupby(wc["wc_id"]).mean().round(3).to_dict(),
        "late_causes": truth["job_truth"]["late_cause"].value_counts().to_dict(),
    }


def check_seed(seed: int) -> dict:
    """Every pre-registered check, plus the context, on one clean world."""
    tables, truth = synth_erp.build_world(seed, messy=False)
    supplier = on_time(tables, truth)
    lead = leadtime_learnability(tables, seed)
    ctx = context(tables, truth)
    median = ctx["median_lead_days"]
    inv = invariants(tables, truth)
    passed = {
        "supplier_on_time": ON_TIME_BAND[0] <= supplier["pooled"] <= ON_TIME_BAND[1],
        "lead_time_order": median["transformer"] > median["enclosure"],
        "leadtime_learnability": lead["gain"] >= LEARNABILITY_GAIN,
        "invariants": all(inv.values()),
    }
    return {
        "seed": seed,
        "pass": passed,
        "supplier": supplier,
        "leadtime": lead,
        "invariants": inv,
        "context": ctx,
    }


def check(seeds=SEEDS) -> list[dict]:
    """Run the checks on each seed, print a summary and write the JSON result."""
    results = [check_seed(s) for s in seeds]
    for r in results:
        verdict = ", ".join(f"{k} {'PASS' if v else 'FAIL'}" for k, v in r["pass"].items())
        print(f"seed {r['seed']}: {verdict}")
        lead, ctx = r["leadtime"], r["context"]
        print(
            f"  on-time {r['supplier']['pooled']:.3f} | lead MAE model "
            f"{lead['mae_lightgbm']:.1f} vs median {lead['mae_family_median']:.1f}"
            f" days (gain {100 * lead['gain']:.0f}%) | hit rate "
            f"{ctx['hit_rate']:.2f} | loss-making {ctx['loss_making_won']:.2f}"
        )
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {RESULT}")
    return results
