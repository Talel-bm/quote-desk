"""How close the cost model gets to what the generator knows (evals only, ADR 3).

    uv run quote-desk forge-oracle

Two oracles, both scored on the backtest's own test jobs:
- plan oracle: the generator's exact planned cost (materials, labor, overhead), without
  the hidden drivers. This is NOT a ceiling: a model can beat it by learning hidden
  drivers from history (audit R2);
- informed oracle: the plan with the two hidden drivers a model could learn from data:
  each customer's extra labor and the month's overtime. Closer to a ceiling.
"Gap closed" = (estimators - model) / (estimators - informed oracle): the share of the
distance from today's practice to the best achievable that the model covers.

This is the only Forge code that may import the generator (import rule in CI).
"""

import numpy as np
import pandas as pd
from faker import Faker

from quote_desk import config
from quote_desk.forge import backtest as bt
from quote_desk.forge.registry import load_planning
from quote_desk.foundation import read
from quote_desk.generate import commodity, synth_erp
from quote_desk.generate import cost_model as cm


def hidden_truth(seed: int) -> tuple[pd.Series, dict[str, float]]:
    """Each customer's hidden labor factor and each month's shop load, replayed in the
    generator's exact order of random draws (same seed -> same values)."""
    rng = np.random.default_rng(seed)
    fake = Faker("en_US")
    fake.seed_instance(seed)
    prices = commodity.load_prices(seed)
    customers = synth_erp.make_customers(rng, fake)
    synth_erp.make_catalog(rng)
    shop_load = synth_erp.make_shop_load(rng, prices["month"])
    return customers.set_index("customer_id")["_labor_factor"], shop_load


def oracles(rows: pd.DataFrame, seed: int = config.SEED) -> pd.DataFrame:
    prices = commodity.load_prices(seed)
    factor, load = hidden_truth(seed)
    plan, informed = [], []
    for _, r in rows.iterrows():
        cfg = synth_erp.item_config(r)
        date = pd.Timestamp(r["quote_date"])
        cost = cm.expected_unit_cost(
            cfg, int(r["quantity"]), commodity.prices_on(prices, date),
            synth_erp.years_since_start(date),
        )  # fmt: skip
        overtime = 1 + cm.OVERTIME_SENSITIVITY * max(0.0, load[date.strftime("%Y-%m")] - 1)
        labor = (cost["labor"] + cost["overhead"]) * factor[r["customer_id"]] * overtime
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
