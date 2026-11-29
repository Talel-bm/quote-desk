"""The shop-backlog cost feature (forge/backlog.py): ERP facts known on the quote date."""

import pandas as pd
import pytest

from quote_desk.forge import backlog
from quote_desk.forge import model as cost_model


def tables():
    """Four jobs on one part: 2 h winding + 1 h test per unit; 10 h and 5 h a week."""
    jobs = pd.DataFrame(
        {
            "job_id": ["A", "B", "C", "D"],
            "part_number": ["P"] * 4,
            "quantity": [5, 1, 2, 3],
            "status": ["won", "won", "lost", "won"],
            "order_date": ["2024-01-01", "2024-01-10", None, None],
            "ship_date": ["2024-01-20", None, None, None],
        }
    )
    routings = pd.DataFrame(
        {
            "part_number": ["P", "P"],
            "work_center": ["WC-WIND", "WC-TEST"],
            "labor_hours": [2.0, 1.0],
        }
    )
    centers = pd.DataFrame({"wc_id": ["WC-WIND", "WC-TEST"], "weekly_hours": [10.0, 5.0]})
    return jobs, routings, centers


def test_hand_checked_backlog_on_three_dates():
    """Jan 5: A open (10 h winding = 1 wk, 5 h test = 1 wk). Jan 15: A and B (12 h, 6 h).
    Jan 25: A shipped Jan 20, B open (blank ship date). Lost C and undated D never count."""
    b = backlog.load(*tables())
    assert b.on("2024-01-05") == {"backlog_WC-WIND": 1.0, "backlog_WC-TEST": 1.0}
    assert b.on("2024-01-15") == {"backlog_WC-WIND": 1.2, "backlog_WC-TEST": pytest.approx(1.2)}
    assert b.on("2024-01-25") == {"backlog_WC-WIND": 0.2, "backlog_WC-TEST": 0.2}


def test_an_order_placed_on_the_quote_date_is_not_yet_known():
    b = backlog.load(*tables())
    assert b.on("2024-01-01")["backlog_WC-WIND"] == 0.0


def test_job_shipping_on_the_date_has_left_the_shop():
    b = backlog.load(*tables())
    assert b.on("2024-01-20")["backlog_WC-WIND"] == pytest.approx(0.2)


def test_add_backlog_adds_one_column_per_work_center_and_replaces_old_ones():
    b = backlog.load(*tables())
    rows = pd.DataFrame({"quote_date": ["2024-01-05", "2024-01-25"], "backlog_WC-WIND": [9, 9]})
    out = backlog.add_backlog(rows, b)
    assert sorted(c for c in out.columns if c.startswith("backlog_")) == sorted(b.columns)
    assert out["backlog_WC-WIND"].tolist() == [1.0, 0.2]


def test_model_features_pick_up_backlog_columns_and_declare_them_known_at_quote():
    assert cost_model.KNOWN_AT[cost_model.BACKLOG_PREFIX + "*"] == "quote"
    df = pd.DataFrame(
        {
            "kva": [75.0], "primary_v": [480], "phase": [3], "k_factor": [1], "gauge": [None],
            "quantity": [1], "should_cost": [1000.0], "sc_material": [600.0],
            "winding": ["copper"], "quote_date": ["2025-06-01"], "product_family": ["transformer"],
            "secondary_v": ["208/120"], "enclosure": ["NEMA 1"], "efficiency": ["DOE 2016"],
            "size": [None], "finish": [None], "nema_rating": [None], "segment": ["OEM"],
            "customer_id": ["C1001"], "backlog_WC-WIND": [1.5], "backlog_WC-TEST": [0.5],
        }
    )  # fmt: skip
    prices = pd.DataFrame({"copper": [9.0] * 5}, index=["2025-01", "2025-02", "2025-03",
                                                        "2025-04", "2025-05"])  # fmt: skip
    X = cost_model.features(df, prices)
    assert ["backlog_WC-TEST", "backlog_WC-WIND"] == [c for c in X.columns if "backlog" in c]
    assert X["backlog_WC-WIND"].iloc[0] == 1.5
