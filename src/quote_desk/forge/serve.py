"""Price an RFQ line with the champion model: a range, its drivers and its evidence.

A request is a configuration, not a part number, so it is first matched to the catalog:
the exact catalog item if one has every stated option, otherwise the closest one (the
same distance as the baseline). Its bill of materials and routing give the should-cost;
the model gives the range.

When the model should not be trusted, the line falls back to the baseline and says why
(`needs_estimator`): no model trained yet, a size outside what the model was trained on,
or no catalog item of that family at all.
"""

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quote_desk.core.quote import PricedLine, RFQLine
from quote_desk.forge.baseline import box_volume, distance, price_line, same
from quote_desk.forge.model import CostModel, features, predict_costs
from quote_desk.forge.should_cost import Planning, should_cost

OPTION_COLUMNS = ["kva", "primary_v", "secondary_v", "phase", "winding", "k_factor",
                  "enclosure", "efficiency", "size", "gauge", "finish", "nema_rating",
                  "amps", "voltage", "circuits", "main_device", "bus_material",
                  "mounting"]  # fmt: skip
FEATURE_NAMES = {  # model features in plain words, for the "what moved the estimate" list
    "log_should_cost": "size and materials",
    "quantity": "quantity",
    "customer_id": "customer history",
    "material_share": "material share",
    "metal_trend_3m": "metal price trend",
    "kva": "kVA",
    "k_factor": "K-factor",
    "efficiency": "efficiency",
    "winding": "winding",
    "segment": "segment",
    "primary_v": "primary voltage",
    "secondary_v": "secondary voltage",
    "phase": "phase",
    "enclosure": "enclosure",
    "size": "box size",
    "gauge": "gauge",
    "finish": "finish",
    "nema_rating": "NEMA rating",
    "product_family": "product family",
    "amps": "amp rating",
    "voltage": "voltage",
    "circuits": "circuits",
    "main_device": "main breaker or lugs",
    "bus_material": "bus material",
    "mounting": "mounting",
}


def feature_label(name: str) -> str:
    """A model feature in plain words; backlog columns name their work center."""
    if name.startswith("backlog_"):
        return f"shop backlog ({name.removeprefix('backlog_')})"
    return FEATURE_NAMES.get(name, name)


@dataclass
class Pricer:
    """Everything needed to price lines with the model, loaded once."""

    model: CostModel
    meta: dict
    metrics: dict
    plan: Planning
    items: pd.DataFrame  # the catalog (finished items)
    history: pd.DataFrame  # cleaned cost history, for similar jobs and the fallback
    metal_prices: pd.DataFrame  # long format, for the fallback baseline


def backlog_on(plan: Planning, as_of: str) -> dict[str, float]:
    """The shop's open backlog on the business date (empty if the plan has none)."""
    return plan.backlog.on(as_of) if plan.backlog is not None else {}


def match_item(line: RFQLine, items: pd.DataFrame) -> tuple[pd.Series | None, bool]:
    """The catalog item for a request: exact if possible, else closest. (item, exact?)"""
    pool = items[items["product_family"] == line.family]
    if pool.empty:
        return None, False
    stated = {k: v for k, v in line.config.items() if v is not None}
    exact = pool
    for key, value in stated.items():
        if exact.empty:
            break
        # A boolean ROW mask: a plain list would select columns once it is empty.
        mask = np.array([same(cell, value) for cell in exact[key]], dtype=bool)
        exact = exact.loc[mask]
    if not exact.empty:
        return exact.iloc[0], True
    scores = [distance(line.config, row) for _, row in pool.iterrows()]
    return pool.iloc[int(np.argmin(scores))], False


MAX_DISTANCE = 1.5  # closest item further than this (e.g. 3 options off) -> an estimator


def outside_training(line: RFQLine, item, exact: bool, facts: dict) -> str | None:
    """Why the model should not be trusted for this request, or None (audit B1).

    The model only knows the box it was trained in: sizes, quantities, and requests close
    to a catalog item. Outside it, a confident-looking range would be a guess.
    """
    if item is None:
        return f"no catalog item of family {line.family}"
    kva = line.config.get("kva")
    lo, hi = facts["kva_range"]
    if kva is not None and not lo <= float(kva) <= hi:
        return f"{kva:g} kVA is outside the trained range ({lo:g}-{hi:g} kVA)"
    size = line.config.get("size")
    if size is not None:
        lo, hi = facts["volume_range"]
        if not lo * 0.9 <= box_volume(size) <= hi * 1.1:
            return f"box size {size} is outside the sizes in the history"
    if line.quantity > facts["max_quantity"]:
        return f"{line.quantity} units is more than any past job ({facts['max_quantity']})"
    if not exact and distance(line.config, item) > MAX_DISTANCE:
        return f"no catalog item is close to this configuration (closest: {item['part_number']})"
    return None


def price_with_model(
    line: RFQLine, pricer: Pricer, customer: dict | None, as_of: str
) -> PricedLine:
    """The model's range for one line, or the baseline with the reason it was used."""
    item, exact = match_item(line, pricer.items)
    reason = outside_training(line, item, exact, pricer.meta["facts"])
    if reason:
        fallback = price_line(line, pricer.history, pricer.metal_prices, as_of[:7])
        return fallback.model_copy(update={"needs_estimator": reason})
    assert item is not None  # checked above

    rate = pricer.meta["facts"]["loaded_rate"]
    sc = should_cost(pricer.plan, str(item["part_number"]), as_of, rate)
    row = (
        {col: item.get(col) for col in OPTION_COLUMNS}
        | {
            "product_family": line.family,
            "part_number": item["part_number"],
            "quantity": line.quantity,
            "quote_date": as_of,
            "sc_material": sc["material"],
            "sc_labor": sc["labor"],
            "should_cost": sc["total"],
            "segment": (customer or {}).get("segment"),
            "customer_id": (customer or {}).get("customer_id"),
        }
        | backlog_on(pricer.plan, as_of)
    )
    df = pd.DataFrame([row])
    costs = predict_costs(pricer.model, df, pricer.plan.prices).iloc[0]
    drivers = pricer.model.factors(features(df, pricer.plan.prices))[0]
    similar = price_line(
        RFQLine(family=line.family, quantity=line.quantity, config=line.config),
        pricer.history, pricer.metal_prices, as_of[:7],
    ).similar  # fmt: skip
    return PricedLine(
        family=line.family,
        quantity=line.quantity,
        config=line.config,
        unit_cost=round(float(costs["p50"]), 2),
        p10=round(float(costs["p10"]), 2),
        p90=round(float(costs["p90"]), 2),
        should_cost={k: round(v, 2) for k, v in sc.items()},
        drivers=[
            (feature_label(n), f) for n, f in drivers if not math.isclose(f, 1.0, abs_tol=0.005)
        ],
        catalog_item=str(item["part_number"]) + ("" if exact else " (closest catalog item)"),
        model_id=pricer.meta["model_id"],
        method="cost model: should-cost x learned ratio, calibrated 80% range",
        similar=similar,
    )


def price_part(
    pricer: Pricer,
    part: str,
    quantity: int,
    customer: dict | None,
    as_of: str,
    plan: Planning | None = None,
) -> dict[str, float]:
    """Expected unit cost and range of a known catalog part, optionally under shocked
    prices (`plan` from should_cost.shock). Used to reprice open quotes."""
    plan = plan or pricer.plan
    item = pricer.items.set_index("part_number").loc[part]
    sc = should_cost(plan, part, as_of, pricer.meta["facts"]["loaded_rate"])
    row = {col: item.get(col) for col in OPTION_COLUMNS} | {
        "product_family": item["product_family"], "part_number": part, "quantity": quantity,
        "quote_date": as_of, "sc_material": sc["material"], "sc_labor": sc["labor"],
        "should_cost": sc["total"], "segment": (customer or {}).get("segment"),
        "customer_id": (customer or {}).get("customer_id"),
    } | backlog_on(pricer.plan, as_of)  # fmt: skip
    # The price-trend feature always reads today's real prices: a scenario moves the cost
    # through should-cost only, not by inventing a trend the model never saw (audit 8a R3).
    costs = predict_costs(pricer.model, pd.DataFrame([row]), pricer.plan.prices).iloc[0]
    return {k: float(costs[k]) for k in ("p10", "p50", "p90")}
