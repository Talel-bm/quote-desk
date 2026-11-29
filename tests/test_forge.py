"""Forge: should-cost, the calibrated cost model, the backtest rules, serving."""

import numpy as np
import pandas as pd
import pytest

from quote_desk import config
from quote_desk.core.quote import RFQLine
from quote_desk.forge import backtest as bt
from quote_desk.forge import model as cost_model
from quote_desk.forge import should_cost as sc
from quote_desk.forge.serve import match_item

ITEMS = pd.DataFrame(
    {
        "part_number": ["TX-A", "TX-B", "CU-COND", "ESTEEL", "SHEET", "HW-M"],
        "item_type": ["finished", "finished", "component", "component", "component", "component"],
        "product_family": ["transformer", "transformer", None, None, None, None],
        "kva": [75.0, 150.0, None, None, None, None],
        "size": [None] * 6,
        "std_cost": [None, None, None, None, None, 90.0],
    }
)
BOMS = pd.DataFrame(
    {
        "parent_part": ["TX-A", "TX-A", "TX-A", "TX-A", "TX-B", "TX-B"],
        "component_part": ["CU-COND", "ESTEEL", "SHEET", "HW-M", "CU-COND", "SHEET"],
        "qty": [10.0, 20.0, None, 1.0, 30.0, 8.0],
    }
)
PRICES_LONG = pd.DataFrame(
    {
        "month": ["2026-09", "2026-09", "2026-10", "2026-10"],
        "metal": ["copper", "electrical_steel", "copper", "electrical_steel"],
        "usd_per_kg": [10.0, 2.0, 12.0, 2.5],
    }
)
POS = pd.DataFrame({"part_number": ["SHEET", "ESTEEL"], "unit_price": [1.0, 2.5]})
ROUTINGS = pd.DataFrame({"part_number": ["TX-A", "TX-A"], "labor_hours": [3.0, 1.0]})


def plan():
    return sc.planning(ITEMS, BOMS, ROUTINGS, PRICES_LONG, POS)


# --- should-cost ---------------------------------------------------------------------
def test_prices_are_those_published_before_the_quote_month():
    p = plan()
    assert sc.known_prices(p, "2026-10-15")["copper"] == 10.0  # September, not October
    assert sc.known_prices(p, "2026-11-02")["copper"] == 12.0
    with pytest.raises(ValueError):
        sc.known_prices(p, "2026-09-30")  # nothing published before September


def test_material_cost_uses_metal_prices_sheet_share_and_kit_cost():
    p = plan()
    assert p.sheet_share == pytest.approx(0.4)  # 1.0 / 2.5, from purchase orders
    # TX-A's blank SHEET quantity is filled from the family (TX-B: 8 kg; no same-size part)
    cost = sc.material_cost(p, "TX-A", "2026-11-05")
    assert cost == pytest.approx(10 * 12.0 + 20 * 2.5 + 8 * 2.5 * 0.4 + 90.0)


def test_an_unfillable_bom_quantity_fails_loudly():
    boms = BOMS.copy()
    boms.loc[2, "component_part"] = "WIRE"  # a component no other part uses
    p = sc.planning(ITEMS, boms, ROUTINGS, PRICES_LONG, POS)
    with pytest.raises(ValueError, match="could not be filled"):
        sc.material_cost(p, "TX-A", "2026-11-05")


def test_missing_bom_quantities_are_filled_from_parts_of_the_same_size():
    items = pd.DataFrame(
        {
            "part_number": ["A", "B", "C"],
            "product_family": ["enclosure"] * 3,
            "kva": [None] * 3,
            "size": ["24x20x8", "24x20x8", "16x12x6"],
        }
    )
    boms = pd.DataFrame(
        {
            "parent_part": ["A", "B", "C"],
            "component_part": ["SHEET"] * 3,
            "qty": [40.0, None, 10.0],
        }
    )
    filled = sc.fill_missing_quantities(items, boms)
    assert filled["qty"].tolist() == [40.0, 40.0, 10.0]  # B takes A's (same size), not C's
    assert filled.attrs["filled"] == 1


def test_loaded_rate_is_non_material_cost_per_routing_hour():
    jobs = pd.DataFrame(
        {
            "part_number": ["TX-A"],
            "quantity": [2],
            "actual_unit_cost": [500.0],
            "actual_material_cost": [200.0],
        }
    )
    # (500 x 2 - 200) / (4 h x 2) = 100 $/h
    assert sc.loaded_rate(jobs, plan().hours) == pytest.approx(100.0)


# --- conformal calibration -----------------------------------------------------------
def test_conformal_adjustment_reaches_the_target_coverage_on_new_data():
    rng = np.random.default_rng(0)
    y_cal, y_new = rng.normal(0, 1, 2000), rng.normal(0, 1, 20000)
    lo, hi = np.full(2000, -0.5), np.full(2000, 0.5)  # far too narrow on purpose
    widen = cost_model.conformal_adjust(lo, hi, y_cal)
    inside = np.mean((y_new >= -0.5 - widen) & (y_new <= 0.5 + widen))
    assert 0.79 <= inside <= 0.82


def synthetic_jobs(n: int, seed: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Jobs whose actual cost = should-cost x a quantity effect x noise."""
    rng = np.random.default_rng(seed)
    qty = rng.choice([1, 2, 5, 10, 20], n)
    should = rng.uniform(500, 5000, n)
    actual = should * qty**-0.1 * rng.lognormal(0, 0.1, n)
    months = pd.date_range("2024-01-01", periods=n, freq="D").strftime("%Y-%m-%d")
    df = pd.DataFrame(
        {
            "quote_date": months,
            "quantity": qty,
            "should_cost": should,
            "sc_material": should * 0.5,
            "actual_unit_cost": actual,
            "product_family": rng.choice(["transformer", "enclosure"], n),
            "winding": "copper",
            "kva": rng.choice([75.0, 150.0], n),
        }
    )
    for col in cost_model.CATEGORICAL:
        if col not in df:
            df[col] = None
    for col in ["primary_v", "phase", "k_factor", "gauge"]:
        df[col] = np.nan
    prices = pd.DataFrame(
        {"copper": 10.0, "aluminum": 3.0, "electrical_steel": 2.0},
        index=pd.date_range("2023-01-01", periods=48, freq="MS").strftime("%Y-%m"),
    )
    return df, prices


def test_model_learns_the_quantity_effect_and_its_range_covers_about_80pct():
    train, prices = synthetic_jobs(1500, seed=1)
    test, _ = synthetic_jobs(1000, seed=2)
    model = cost_model.train(train, prices)
    q = cost_model.predict_costs(model, test, prices)
    assert (q["p10"] <= q["p50"]).all() and (q["p50"] <= q["p90"]).all()  # never cross
    inside = (
        (test["actual_unit_cost"] >= q["p10"]) & (test["actual_unit_cost"] <= q["p90"])
    ).mean()
    assert 0.74 <= inside <= 0.86
    base = bt.wape(
        test["should_cost"].to_numpy(),
        test["actual_unit_cost"].to_numpy(),
        test["quantity"].to_numpy(),
    )
    ours = bt.wape(
        q["p50"].to_numpy(), test["actual_unit_cost"].to_numpy(), test["quantity"].to_numpy()
    )
    assert ours < base / 2  # it learned qty^-0.1, which should-cost alone ignores


def test_every_feature_is_known_at_quote_time():
    assert set(cost_model.KNOWN_AT.values()) == {"quote"}
    forbidden = {"notes", "actual_unit_cost", "actual_material_cost", "actual_labor_cost",
                 "ship_date", "status", "outlier_z", "is_outlier", "needs_review"}  # fmt: skip
    assert not forbidden & set(cost_model.NUMERIC + cost_model.CATEGORICAL)


def test_metal_trend_only_uses_published_months():
    months = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]
    prices = pd.DataFrame({"copper": [10.0, 10.0, 10.0, 11.0, 99.0]}, index=months)
    assert cost_model.metal_trend(prices, "copper", "2026-10") == pytest.approx(0.10)


# --- backtest rules ------------------------------------------------------------------
def test_wape_and_wilson():
    assert bt.wape(np.array([110.0, 90.0]), np.array([100.0, 100.0]), np.array([1, 3])) == 0.1
    lo, hi = bt.wilson(80, 100)
    assert lo < 0.8 < hi and hi - lo < 0.17


def test_verdict_applies_the_preregistered_rules_as_written():
    summary = {
        "vs_estimators": {"ci_low": 0.001},
        "vs_best_baseline": {"ci_low": -0.001},
        "coverage": {"ci": [0.81, 0.86]},
    }
    assert bt.verdict(summary) == {
        "beats_estimators": True,
        "beats_best_baseline": False,  # a CI touching 0 is a fail
        "coverage_ok": False,  # 0.80 outside the CI
    }


needs_data = pytest.mark.skipif(
    not config.FOUNDATION_DB.exists(), reason="run quote-desk generate + clean first"
)


@needs_data
def test_a_fold_trains_only_on_jobs_shipped_before_its_origin():
    from quote_desk.forge.registry import load_planning
    from quote_desk.foundation import read

    history = read.cost_history()
    fold = bt.run_fold(history, load_planning(), "2026-02-01")
    quoted = pd.to_datetime(fold.test["quote_date"])
    assert quoted.min() >= pd.Timestamp("2026-02-01") and quoted.max() < pd.Timestamp("2026-05-01")
    late = history[pd.to_datetime(history["ship_date"]) >= pd.Timestamp("2026-02-01")]
    assert not late.empty  # such jobs exist, and run_fold must not have trained on them


# --- serving -------------------------------------------------------------------------
def test_a_request_matches_the_exact_catalog_item_or_the_closest_size():
    items = pd.DataFrame(
        {
            "part_number": ["TX-75", "TX-150", "TX-500"],
            "product_family": ["transformer"] * 3,
            "kva": [75.0, 150.0, 500.0],
            "primary_v": [480.0, 600.0, 600.0],  # stored as floats by pandas
        }
    )
    exact, is_exact = match_item(
        RFQLine(family="transformer", quantity=1, config={"kva": 150.0, "primary_v": 600}), items
    )
    assert exact["part_number"] == "TX-150" and is_exact  # 600 == 600.0
    close, is_exact = match_item(
        RFQLine(family="transformer", quantity=1, config={"kva": 100.0, "primary_v": 480}), items
    )
    assert close["part_number"] == "TX-75" and not is_exact


def test_no_exact_match_falls_back_to_the_closest_item():  # never again: KeyError 'winding'
    items = pd.DataFrame(
        {
            "part_number": ["TX-1", "TX-2"],
            "product_family": ["transformer"] * 2,
            "kva": [1000.0, 750.0],
            "primary_v": [480.0, 4160.0],
            "winding": ["aluminum", "copper"],
        }
    )
    line = RFQLine(
        family="transformer",
        quantity=12,
        config={"kva": 1000.0, "primary_v": 4160, "winding": "copper"},  # no exact item
    )
    item, exact = match_item(line, items)
    assert not exact and item["part_number"] in {"TX-1", "TX-2"}
