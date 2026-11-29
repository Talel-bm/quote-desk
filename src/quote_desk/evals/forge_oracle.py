"""How close the cost model gets to what the generator knows (evals only, ADR 3).

    uv run quote-desk forge-oracle

Two oracles, both scored on the backtest's own test jobs:
- plan oracle: the generator's exact planned cost (materials, labor, overhead), without
  the hidden drivers. This is NOT a ceiling: a model can beat it by learning hidden
  drivers from history (audit R2);
- informed oracle: the plan with the two hidden drivers a model could learn from data:
  each customer's extra labor and the overtime premium of the weeks the job was built
  (Step 4b: from the shop's queue, read from the truth tables). Closer to a ceiling.
"Gap closed" = (estimators - model) / (estimators - informed oracle): the share of the
distance from today's practice to the best achievable that the model covers.

This is the only Forge code that may import the generator (import rule in CI).
"""

import sqlite3

import pandas as pd

from quote_desk import config
from quote_desk.forge import backtest as bt
from quote_desk.forge.registry import load_planning
from quote_desk.foundation import read
from quote_desk.generate import commodity, synth_erp
from quote_desk.generate import cost_model as cm


def hidden_truth(seed: int) -> tuple[pd.Series, pd.Series]:
    """Each customer's hidden labor factor and each job's overtime share, from the
    generator's truth tables (truth/north.sqlite, written by `generate`; evals only).

    Refuses a truth file built from another seed (audit R3)."""
    with sqlite3.connect(config.TRUTH_DB) as conn:
        built = int(pd.read_sql("SELECT seed FROM meta", conn)["seed"].iloc[0])
        if built != seed:
            raise ValueError(f"truth file is for seed {built}, not {seed}: run generate")
        customers = pd.read_sql("SELECT customer_id, labor_factor FROM customer_truth", conn)
        jobs = pd.read_sql("SELECT job_id, overtime_share FROM job_truth", conn)
    return (
        customers.set_index("customer_id")["labor_factor"],
        jobs.set_index("job_id")["overtime_share"],
    )


def oracles(rows: pd.DataFrame, seed: int = config.SEED) -> pd.DataFrame:
    """Add the plan oracle and the informed oracle (plan + customer extra work + the
    overtime premium the shop's queue really charged that job)."""
    prices = commodity.load_prices(seed)
    factor, overtime = hidden_truth(seed)
    plan, informed = [], []
    for _, r in rows.iterrows():
        cfg = synth_erp.item_config(r)
        date = pd.Timestamp(r["quote_date"])
        cost = cm.expected_unit_cost(
            cfg, int(r["quantity"]), commodity.prices_on(prices, date),
            synth_erp.years_since_start(date),
        )  # fmt: skip
        if r["job_id"] not in overtime.index:  # never a silent 0 (audit R3)
            raise KeyError(f"{r['job_id']} has no truth row: regenerate")
        premium = 1 + cm.OVERTIME_PREMIUM * float(overtime[r["job_id"]])
        labor = (cost["labor"] + cost["overhead"]) * factor[r["customer_id"]] * premium
        plan.append(cost["total"])
        informed.append(cost["material"] + labor)
    return rows.assign(plan_oracle=plan, informed_oracle=informed)


def report(seed: int = config.SEED) -> dict[str, float]:
    rows, _ = bt.backtest(read.cost_history(), load_planning())
    rows = oracles(rows.dropna(subset=list(bt.METHODS)), seed)
    a, q = rows["actual_unit_cost"].to_numpy(), rows["quantity"].to_numpy()
    methods = ("model", "estimator_implied", "plan_oracle", "informed_oracle")
    w = {m: bt.wape(rows[m].to_numpy(), a, q) for m in methods}
    w["gap_closed"] = (w["estimator_implied"] - w["model"]) / (
        w["estimator_implied"] - w["informed_oracle"]
    )
    for name, value in w.items():
        print(f"{name:18} {100 * value:6.1f}%")
    return w
