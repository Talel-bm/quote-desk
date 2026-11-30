"""Should-cost: what a product should cost from ERP planning data alone.

    should-cost = sum(BOM quantity x price known at the quote date) + routing hours x rate

Everything comes from Foundation's cleaned ERP tables, never from the generator (ADR 6):
- metal prices: the latest month published BEFORE the quote month (a quote cannot know
  this month's average yet);
- sheet steel has no public index: it is priced at a fixed share of the electrical-steel
  index, the share read from the plant's sheet-steel purchase-order lines against the index
  (lines with a blank price are skipped);
- hardware kits: their standard cost from the item master;
- labor: routing hours x a "loaded" rate (labor plus overhead per hour), measured on
  recent jobs in the training window (`loaded_rate`).
The cost model then learns only what should-cost misses (ratio target, ADR 6).
"""

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from quote_desk.forge.backlog import Backlog, add_backlog

# Customer: "copper wire and copper bus are bought on the copper index, aluminum strip and
# bus on the aluminum index, core steel on the electrical-steel index."
METAL_OF = {"CU-COND": "copper", "AL-COND": "aluminum", "ESTEEL": "electrical_steel",
            "BUS-CU": "copper", "BUS-AL": "aluminum"}  # fmt: skip


@dataclass
class Planning:
    """The ERP planning data should-cost needs, loaded once."""

    boms: pd.DataFrame  # parent_part, component_part, qty (kg or ea, already in kg)
    hours: pd.Series  # part_number -> routing labor hours per unit
    std_cost: pd.Series  # component part -> standard cost (hardware kits)
    prices: pd.DataFrame  # month x metal -> $/kg
    sheet_share: float  # sheet steel $/kg as a share of electrical steel $/kg
    backlog: Backlog | None = None  # open shop work on any date (Step 4b feature)


def fill_missing_quantities(items: pd.DataFrame, boms: pd.DataFrame) -> pd.DataFrame:
    """Fill blank BOM quantities (Foundation leaves missing values to Forge).

    A missing quantity takes the median quantity of the same component on parts of the
    same size (kVA for transformers, box size for enclosures, amps and circuits for
    panelboards, whose breaker count follows the circuits: audit 4c B4);
    if none, the
    median over all parts of the family. The number filled is kept in `filled`.
    """
    size = items.set_index("part_number")
    blank = pd.Series(pd.NA, index=size.index)
    amps = size["amps"] if "amps" in size.columns else blank
    circuits = size["circuits"] if "circuits" in size.columns else blank  # breakers follow it
    key = (
        size["kva"].astype("string")
        .fillna(size["size"].astype("string"))
        .fillna(amps.astype("string") + "A-" + circuits.astype("string") + "C")
    )  # fmt: skip
    out = boms.assign(
        size_key=boms["parent_part"].map(key),
        family=boms["parent_part"].map(size["product_family"]),
    )
    by_size = out.groupby(["component_part", "size_key"])["qty"].transform("median")
    by_family = out.groupby(["component_part", "family"])["qty"].transform("median")
    missing = out["qty"].isna()
    out["qty"] = out["qty"].fillna(by_size).fillna(by_family)
    out.attrs["filled"] = int(missing.sum())
    return out.drop(columns=["size_key", "family"])


def planning(items, boms, routings, prices_long, purchase_orders, backlog=None) -> Planning:
    """Build the planning data from Foundation's cleaned tables."""
    boms = fill_missing_quantities(items, boms)
    hours = routings.groupby("part_number")["labor_hours"].sum()
    std_cost = items.set_index("part_number")["std_cost"].dropna()
    prices = prices_long.pivot(index="month", columns="metal", values="usd_per_kg").sort_index()
    # Sheet steel's price as a share of the electrical-steel index, from the plant's
    # sheet-steel purchase orders and the index of the month they were ordered.
    pos = purchase_orders.dropna(subset=["unit_price", "order_date"])
    sheet = pos[pos["part_number"] == "SHEET"]
    if sheet.empty:
        raise ValueError("no sheet-steel purchase order to price sheet steel from")
    index = prices["electrical_steel"]
    months = sheet["order_date"].astype(str).str[:7].map(lambda m: index[index.index <= m].iloc[-1])
    sheet_share = float((sheet["unit_price"] / months).median())
    return Planning(boms, hours, std_cost, prices, sheet_share, backlog)


def known_prices(plan: Planning, quote_date: str) -> pd.Series:
    """Metal prices of the latest month strictly before the quote's month."""
    month = str(quote_date)[:7]
    earlier = plan.prices[plan.prices.index < month]
    if earlier.empty:
        raise ValueError(f"no metal price published before {month}")
    return earlier.iloc[-1]


def material_cost(plan: Planning, part: str, quote_date: str) -> float:
    """Material cost per unit of a catalog part at the prices known on the quote date."""
    lines = plan.boms[plan.boms["parent_part"] == part]
    if lines.empty:
        raise KeyError(f"no BOM for {part}")
    if lines["qty"].isna().any():  # never a silent NaN cost
        raise ValueError(f"{part}: a BOM quantity is missing and could not be filled")
    prices = known_prices(plan, quote_date)
    total = 0.0
    for component, qty in zip(lines["component_part"], lines["qty"], strict=True):
        if component in METAL_OF:
            total += qty * prices[METAL_OF[component]]
        elif component == "SHEET":
            total += qty * prices["electrical_steel"] * plan.sheet_share
        else:
            total += qty * float(plan.std_cost.get(component, 0.0))
    return float(total)


def loaded_rate(jobs: pd.DataFrame, hours: pd.Series) -> float:
    """Labor plus overhead per routing hour, the median over the given (past) jobs."""
    h = jobs["part_number"].map(hours) * jobs["quantity"]
    non_material = jobs["actual_unit_cost"] * jobs["quantity"] - jobs["actual_material_cost"]
    rate = (non_material / h).replace([np.inf, -np.inf], np.nan).dropna()
    return float(rate.median())


def should_cost(plan: Planning, part: str, quote_date: str, rate: float) -> dict[str, float]:
    """Material, labor and total should-cost per unit for one catalog part."""
    material = material_cost(plan, part, quote_date)
    labor = float(plan.hours.get(part, np.nan)) * rate
    return {"material": material, "labor": labor, "total": material + labor}


def add_should_cost(df: pd.DataFrame, plan: Planning, rate: float) -> pd.DataFrame:
    """Add should-cost columns to rows with `part_number` and `quote_date`, and the shop's
    open backlog on the quote date when the planning data has it."""
    parts = [
        should_cost(plan, p, d, rate)
        for p, d in zip(df["part_number"], df["quote_date"], strict=True)
    ]
    out = df.copy()
    out["sc_material"] = [s["material"] for s in parts]
    out["sc_labor"] = [s["labor"] for s in parts]
    out["should_cost"] = [s["total"] for s in parts]
    return add_backlog(out, plan.backlog) if plan.backlog is not None else out


def shock(plan: Planning, metal: str, change: float) -> Planning:
    """The same planning data with one metal's latest published price moved by `change`
    (e.g. +0.12 for copper up 12%): the "what if copper moves" scenario."""
    prices = plan.prices.copy()
    prices.loc[prices.index[-1], metal] *= 1 + change
    return replace(plan, prices=prices)
