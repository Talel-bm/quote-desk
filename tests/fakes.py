"""Shared test doubles: a tiny cost history, metal prices, one customer, fake deps."""

from datetime import datetime

import pandas as pd

from quote_desk.core.clock import FixedClock
from quote_desk.forge.baseline import price_line
from quote_desk.intake.llm import FakeLLM
from quote_desk.services.rfq import Deps
from quote_desk.services.worker import load_default_policy

CUSTOMER = {
    "customer_id": "C1",
    "name": "Acme",
    "segment": "utility",
    "email_domain": "acme.com",
    "contact_email": "buyer@acme.com",
}
JOBS = [
    (75, "copper", 9000),
    (150, "copper", 14000),
    (75, "aluminum", 7000),
    (500, "copper", 40000),
]
PRICES = pd.DataFrame(
    {"month": ["2025-01", "2026-11"], "metal": ["copper", "copper"], "usd_per_kg": [9.0, 13.5]}
)


def history() -> pd.DataFrame:
    """Four past transformer jobs, all bought when copper was 9.0 $/kg, half material."""
    return pd.DataFrame(
        {
            "job_id": f"J{i}",
            "product_family": "transformer",
            "kva": kva,
            "winding": winding,
            "quote_date": "2025-01-15",
            "actual_unit_cost": cost,
            "actual_material_cost": cost * 0.5,  # one unit per job: half material
            "quantity": 1,
            "is_outlier": 0,
            "description": f"XFMR {kva}KVA {winding}",
        }
        for i, (kva, winding, cost) in enumerate(JOBS)
    )


def narrow_model(line, customer, as_of):
    """A stand-in cost model: the baseline cost with a known, narrow +-5% range."""
    priced = price_line(line, history(), PRICES, as_of[:7])
    cost = priced.unit_cost
    return priced.model_copy(update={"p10": cost * 0.95, "p90": cost * 1.05, "model_id": "fake"})


def fake_deps(price=narrow_model) -> Deps:
    return Deps(
        llm=FakeLLM(),
        policy=load_default_policy(),
        history=history(),
        prices=PRICES,
        find_customer=lambda d: CUSTOMER if d == "acme.com" else None,
        clock=FixedClock(datetime(2026, 11, 20, 9)),
        price=price,
    )
