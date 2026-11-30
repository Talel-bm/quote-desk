"""Suppliers and purchase orders of the fictional plant (Step 4b).

Each purchased component has 2-3 approved suppliers. Every supplier has hidden habits the
ERP never states: how often it delivers on time, how many days it slips when it does not,
how far its prices sit from the metal index, and whether it warns the plant before a slip
(an announced slip shows as a revised date; a silent one only shows when the goods are
late). One supplier has a planted disruption (a bad quarter) so later steps can tell a
supplier's normal lateness from an event.

Only the ERP columns of a purchase order go to the ERP; the true arrival, the slip and
its cause go to the truth tables (evals only).
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from faker import Faker

from quote_desk.generate import commodity
from quote_desk.generate import cost_model as cm

# Component -> (supplier kind in the name, number of suppliers, standard lead days).
COMPONENT_SUPPLY = {
    "CU-COND": ("Copper Wire", 3, 21),
    "AL-COND": ("Aluminum", 2, 21),
    "ESTEEL": ("Electrical Steel", 3, 35),  # grain-oriented steel: the long pole
    "SHEET": ("Steel Service", 2, 10),
    "HW": ("Industrial Supply", 2, 7),  # one supplier group serves every hardware kit
    "BUS": ("Bus Bar", 2, 14),  # copper and aluminum bus for panelboards
    "BRK": ("Electrical Distribution", 2, 28),  # every breaker: long leads, slippy
}
# Breaker distributors are less reliable than the metal mills (SPEC 1.2: "supplier slips").
ON_TIME_BY_GROUP = {"BRK": (0.74, 0.86)}
PREFERRED_SHARE = 0.6  # the first supplier of a component gets 60% of the orders

ON_TIME_RANGE = (0.82, 0.95)  # hidden on-time rate per supplier
SLIP_MEAN_DAYS = (4.0, 14.0)  # hidden mean slip when late (lognormal around it)
ANNOUNCE_RANGE = (0.3, 0.7)  # hidden share of slips announced with a revised date
PRICE_BIAS_SIGMA = 0.04  # a supplier's prices sit a few % above or below the index
PRICE_NOISE_SIGMA = 0.045  # and move a little from order to order
EARLY_DAYS = 3  # on-time goods arrive 0-3 days before the promised date

# The planted disruption: the preferred copper-wire supplier has a bad quarter.
DISRUPTION = {
    "component": "CU-COND",
    "start": pd.Timestamp("2025-03-01"),
    "end": pd.Timestamp("2025-05-31"),
    "on_time": 0.35,
    "slip_multiplier": 2.5,
}


@dataclass
class Supplier:
    """One supplier with its hidden habits (only id, name and country reach the ERP)."""

    supplier_id: str
    name: str
    country: str
    component: str  # a component part number, or "HW" for all hardware kits
    lead_days: int  # standard (quoted) lead time
    on_time: float
    slip_mean: float
    announce: float
    price_bias: float


def make_suppliers(rng: np.random.Generator, fake: Faker) -> list[Supplier]:
    """About a dozen suppliers, 2-3 per purchased component, with hidden habits."""
    suppliers: list[Supplier] = []
    for component, (kind, count, lead) in COMPONENT_SUPPLY.items():
        for _ in range(count):
            suppliers.append(
                Supplier(
                    supplier_id=f"S{101 + len(suppliers)}",
                    name=f"{fake.last_name()} {kind}",
                    country=str(rng.choice(["US", "CA"], p=[0.6, 0.4])),
                    component=component,
                    # Each supplier quotes its own lead time around the standard one.
                    lead_days=int(lead + rng.integers(-3, 4)),
                    on_time=float(rng.uniform(*ON_TIME_BY_GROUP.get(component, ON_TIME_RANGE))),
                    slip_mean=float(rng.uniform(*SLIP_MEAN_DAYS)),
                    announce=float(rng.uniform(*ANNOUNCE_RANGE)),
                    price_bias=float(rng.lognormal(0, PRICE_BIAS_SIGMA)),
                )
            )
    return suppliers


def supply_group(part_number: str) -> str:
    """The supplier group of a component: hardware kits, bus bars and breakers each share
    one group ("HW", "BUS", "BRK"); raw materials are their own group."""
    prefix = part_number.split("-")[0]
    return prefix if prefix in ("HW", "BUS", "BRK") else part_number


def suppliers_table(suppliers: list[Supplier]) -> pd.DataFrame:
    """The ERP's supplier master: no hidden habit is written here."""
    return pd.DataFrame(
        [
            {
                "supplier_id": s.supplier_id,
                "name": s.name,
                "country": s.country,
                "payment_terms": "Net 30",
            }
            for s in suppliers
        ]
    )


def supplier_items_table(suppliers: list[Supplier], components: pd.DataFrame) -> pd.DataFrame:
    """The approved vendor list: which supplier sells which component, at what quoted lead."""
    rows = []
    for s in suppliers:
        for part in components["part_number"]:
            if supply_group(part) == s.component:
                rows.append(
                    {
                        "supplier_id": s.supplier_id,
                        "part_number": part,
                        "std_lead_days": s.lead_days,
                        "preferred": int(s.supplier_id == first_supplier(suppliers, s.component)),
                    }
                )
    return pd.DataFrame(rows)


def first_supplier(suppliers: list[Supplier], group: str) -> str:
    return next(s.supplier_id for s in suppliers if s.component == group)


def pick_supplier(rng, suppliers: list[Supplier], part_number: str) -> Supplier:
    """The preferred supplier gets 60% of the orders; the others share the rest."""
    pool = [s for s in suppliers if s.component == supply_group(part_number)]
    weights = np.full(len(pool), (1 - PREFERRED_SHARE) / max(1, len(pool) - 1))
    weights[0] = PREFERRED_SHARE if len(pool) > 1 else 1.0
    return pool[int(rng.choice(len(pool), p=weights / weights.sum()))]


def in_disruption(supplier: Supplier, suppliers: list[Supplier], date: pd.Timestamp) -> bool:
    """True when this order falls in the planted disruption of the preferred copper supplier."""
    d = DISRUPTION
    return (
        supplier.supplier_id == first_supplier(suppliers, d["component"])
        and d["start"] <= date <= d["end"]
    )


def delivery(rng, supplier: Supplier, promised: pd.Timestamp, disrupted: bool) -> dict:
    """When the goods really arrive, and whether the supplier warned of a slip.

    On time: 0-3 days early or on the day. Late: a lognormal slip around the supplier's
    mean (2.5x longer in a disruption). A late supplier announces the slip with
    probability `announce`; the revised date it gives is the true arrival +/- 2 days.
    """
    on_time = DISRUPTION["on_time"] if disrupted else supplier.on_time
    if rng.random() < on_time:
        arrival = promised - pd.Timedelta(days=int(rng.integers(0, EARLY_DAYS + 1)))
        return {"arrival": arrival, "slip_days": 0, "cause": "none", "revised": None}
    mean = supplier.slip_mean * (DISRUPTION["slip_multiplier"] if disrupted else 1.0)
    slip = max(1, int(round(rng.lognormal(np.log(mean), 0.5))))
    arrival = promised + pd.Timedelta(days=slip)
    revised = None
    if rng.random() < supplier.announce:
        revised = arrival + pd.Timedelta(days=int(rng.integers(-2, 3)))
    cause = "disruption" if disrupted else "supplier late"
    return {"arrival": arrival, "slip_days": slip, "cause": cause, "revised": revised}


def unit_price(rng, supplier: Supplier, part: str, date, prices) -> float:
    """What this supplier charges per kg (metals) or per piece (the rest) on `date`.

    The base is the cost model's component price at the order month's index (sheet steel
    at its share of electrical steel, pieces at standard cost); the supplier's bias and an
    order-to-order noise make the price spread the actual material cost reflects.
    """
    base = cm.component_price(part, commodity.prices_on(prices, date))
    return float(base * supplier.price_bias * rng.lognormal(0, PRICE_NOISE_SIGMA))


def place_order(rng, suppliers, part, qty, uom, order_date, prices) -> dict:
    """One purchase-order line for a won job: supplier, price, promise and true arrival."""
    supplier = pick_supplier(rng, suppliers, part)
    promised = order_date + pd.Timedelta(days=supplier.lead_days)
    disrupted = in_disruption(supplier, suppliers, order_date)
    price = unit_price(rng, supplier, part, order_date, prices)
    return {
        "supplier": supplier,
        "part_number": part,
        "qty": qty,
        "uom": uom,
        "unit_price": price,
        "order_date": order_date,
        "promised": promised,
        **delivery(rng, supplier, promised, disrupted),
    }
