"""Step 4b: suppliers, purchase orders and the shop's weekly hour buckets."""

import numpy as np
import pandas as pd
import pytest
from faker import Faker

from quote_desk.foundation import clean
from quote_desk.foundation.contracts.lakeshore_erp import CONTRACT
from quote_desk.generate import commodity, shop, supply, synth_erp, world_check
from quote_desk.generate import cost_model as cm


@pytest.fixture(scope="module")
def world():
    """A small clean world (600 quotes) and its truth, shared by this file."""
    return synth_erp.build_world(seed=7, n_jobs=600, messy=False)


@pytest.fixture(scope="module")
def messy():
    return synth_erp.build_erp(seed=7, n_jobs=600)


# --- Shop: hand-checked bookings ---------------------------------------------------
TEST_BAY = shop.WORK_CENTERS["WC-TEST"][1]  # regular hours per week
WEEK = 10  # an ordinary week (not Christmas)


def test_booking_fills_regular_then_overtime_then_next_week():
    s = shop.Shop()
    overtime = TEST_BAY * shop.OVERTIME_CAP
    end = s.book("J1", "WC-TEST", TEST_BAY + overtime + 5.0, WEEK)
    assert end == WEEK + 1
    assert s.used_regular["WC-TEST", WEEK] == TEST_BAY
    assert s.used_overtime["WC-TEST", WEEK] == overtime
    assert s.used_regular["WC-TEST", WEEK + 1] == pytest.approx(5.0)
    assert s.used_overtime["WC-TEST", WEEK + 1] == 0.0


def test_overtime_cap_is_a_quarter_of_regular_hours_hand_checked():
    """The test bay works 37 h a week plus at most 9.25 h overtime: 100 h take 3 weeks."""
    s = shop.Shop()
    assert s.book("J", "WC-TEST", 100.0, WEEK) == WEEK + 2
    assert s.used_overtime["WC-TEST", WEEK] == pytest.approx(9.25)
    assert s.used_regular["WC-TEST", WEEK + 2] == pytest.approx(100.0 - 2 * 46.25)


def test_later_orders_only_get_what_is_left_fifo():
    s = shop.Shop()
    s.book("first", "WC-TEST", TEST_BAY, WEEK)  # takes every regular hour
    s.book("second", "WC-TEST", 4.0, WEEK)
    second = s.bookings["second"]
    assert [(b.week, b.regular, b.overtime) for b in second] == [(WEEK, 0.0, 4.0)]


def test_overtime_premium_is_shared_by_everyone_in_that_week():
    """First job all regular, second all overtime: both carry the week's share."""
    s = shop.Shop()
    overtime = TEST_BAY * shop.OVERTIME_CAP
    s.book("A", "WC-TEST", TEST_BAY, WEEK)
    s.book("B", "WC-TEST", overtime, WEEK)
    week_share = overtime / (TEST_BAY + overtime)
    assert s.overtime_share("A") == pytest.approx(week_share)
    assert s.overtime_share("B") == pytest.approx(week_share)
    assert s.overtime_share("nobody") == 0.0


def test_christmas_week_is_closed():
    christmas = shop.week_of("2024-12-25")
    assert shop.is_shutdown(christmas) and not shop.is_shutdown(christmas + 1)
    s = shop.Shop()
    assert s.book("J", "WC-WIND", 10.0, christmas) == christmas + 1
    assert s.used_regular["WC-WIND", christmas] == 0.0


def test_operations_run_in_routing_order_from_the_ready_week():
    s = shop.Shop()
    ready = shop.week_start(WEEK) + pd.Timedelta(days=2)
    end = s.run_job("J", [("WC-WIND", 10.0), ("WC-TEST", 2.0)], ready)
    assert end == WEEK
    assert [b.wc for b in s.bookings["J"]] == ["WC-WIND", "WC-TEST"]


def test_booked_load_is_hours_over_regular_capacity():
    s = shop.Shop()
    s.book("J", "WC-TEST", 20.0, WEEK)
    capacity = sum(h for _, h in shop.WORK_CENTERS.values())
    assert s.booked_load(shop.week_start(WEEK), weeks=1) == pytest.approx(20.0 / capacity)


def test_weekend_arrivals_start_next_monday():
    saturday = shop.week_start(WEEK) + pd.Timedelta(days=5)
    friday = shop.week_start(WEEK) + pd.Timedelta(days=4)
    assert synth_erp.first_work_week(saturday) == WEEK + 1
    assert synth_erp.first_work_week(friday) == WEEK


# --- Suppliers ---------------------------------------------------------------------
@pytest.fixture(scope="module")
def suppliers():
    fake = Faker("en_US")
    fake.seed_instance(1)
    return supply.make_suppliers(np.random.default_rng(1), fake)


def test_two_or_three_suppliers_per_component(suppliers):
    assert len(suppliers) == sum(n for _, n, _ in supply.COMPONENT_SUPPLY.values()) == 16
    counts = pd.Series([s.component for s in suppliers]).value_counts()
    assert counts.between(2, 3).all()


def test_supplier_master_hides_the_habits(suppliers):
    table = supply.suppliers_table(suppliers)
    assert set(table.columns) == {"supplier_id", "name", "country", "payment_terms"}


def test_delivery_rules(suppliers):
    rng = np.random.default_rng(3)
    s = suppliers[0]
    promised = pd.Timestamp("2024-06-10")
    draws = [supply.delivery(rng, s, promised, disrupted=False) for _ in range(3000)]
    on_time = [d for d in draws if d["slip_days"] == 0]
    late = [d for d in draws if d["slip_days"] > 0]
    assert all(promised - pd.Timedelta(days=3) <= d["arrival"] <= promised for d in on_time)
    assert all(d["arrival"] == promised + pd.Timedelta(days=d["slip_days"]) for d in late)
    assert all(d["revised"] is None for d in on_time)  # nothing to announce
    assert any(d["revised"] is None for d in late) and any(d["revised"] for d in late)
    assert len(on_time) / len(draws) == pytest.approx(s.on_time, abs=0.03)


def test_disruption_hits_only_the_preferred_copper_supplier_in_its_window(suppliers):
    copper = [s for s in suppliers if s.component == "CU-COND"]
    inside = pd.Timestamp("2025-04-01")
    assert supply.in_disruption(copper[0], suppliers, inside)
    assert not supply.in_disruption(copper[1], suppliers, inside)
    assert not supply.in_disruption(copper[0], suppliers, pd.Timestamp("2025-07-01"))


def test_preferred_supplier_gets_about_sixty_percent(suppliers):
    rng = np.random.default_rng(4)
    picks = [supply.pick_supplier(rng, suppliers, "ESTEEL").supplier_id for _ in range(4000)]
    first = supply.first_supplier(suppliers, "ESTEEL")
    assert np.mean([p == first for p in picks]) == pytest.approx(0.6, abs=0.03)


# --- The world ---------------------------------------------------------------------
def test_world_invariants_hold(world):
    tables, truth = world
    assert all(world_check.invariants(tables, truth).values())


def test_every_won_job_buys_exactly_its_bom(world):
    tables, _ = world
    po, boms = tables["purchase_orders"], tables["boms"]
    won = tables["jobs"].query("status == 'won'")
    for _, job in won.head(40).iterrows():
        bought = set(po.loc[po["job_id"] == job["job_id"], "part_number"])
        assert bought == set(boms.loc[boms["parent_part"] == job["part_number"], "component_part"])
    assert set(po["job_id"]) == set(won["job_id"])


def test_po_quantity_is_bom_times_quantity_with_scrap(world):
    """Every PO line buys what purchase_lines says for that job, nothing else."""
    tables, _ = world
    items = tables["items"].set_index("part_number")
    jobs = tables["jobs"].set_index("job_id")
    po = tables["purchase_orders"]
    for job_id, lines in list(po.groupby("job_id"))[:40]:
        job = jobs.loc[job_id]
        cfg = synth_erp.item_config(items.loc[job["part_number"]])
        expected = {p: q for p, q, _ in synth_erp.purchase_lines(cfg, int(job["quantity"]))}
        assert dict(zip(lines["part_number"], lines["qty"], strict=True)) == expected


def test_po_quantity_matches_the_erp_bom_table(world):
    """Independent of purchase_lines: PO kg = the ERP BOM's kg per unit x qty x 1.04
    (BOM stored to 0.01 kg, PO to 0.1 kg), kits = quantity (audit N6)."""
    tables, _ = world
    po = tables["purchase_orders"].merge(
        tables["jobs"][["job_id", "part_number", "quantity"]].rename(
            columns={"part_number": "parent_part"}
        )
    )
    po = po.merge(tables["boms"], left_on=["parent_part", "part_number"],
                  right_on=["parent_part", "component_part"], suffixes=("", "_bom"))  # fmt: skip
    assert len(po) == len(tables["purchase_orders"])  # every PO line is a BOM line
    kg = po[po["uom"] == "kg"]
    expected = kg["qty_bom"] * kg["quantity"] * cm.SCRAP_FACTOR
    assert ((kg["qty"] - expected).abs() <= 0.05 + 0.005 * kg["quantity"] * 1.04 + 1e-9).all()
    pieces = po[po["uom"] == "ea"]  # kits and breakers: BOM pieces per unit x quantity
    assert (pieces["qty"] == pieces["qty_bom"] * pieces["quantity"]).all()


def test_quote_copies_carry_no_order_dates(messy):
    """Never again (audit N3): a quote record is not an order."""
    quotes = messy["jobs"][messy["jobs"]["status"] == "quote"]
    assert quotes["order_date"].isna().all() and quotes["promised_ship_date"].isna().all()


def test_unknown_supplier_never_lands_on_a_repeated_line():
    """Never again (audit R2): on a repeated line the orphan was quarantined, not reviewed."""
    tables = synth_erp.build_erp(seed=7, n_jobs=300, messy=False)
    for k in range(40):
        rng = np.random.default_rng([k, 1])
        pos = synth_erp.add_unknown_supplier(
            synth_erp.add_repeated_pos(tables["purchase_orders"], rng), rng
        )
        repeated = pos["po_number"].duplicated(keep=False)
        assert not (repeated & (pos["supplier_id"] == "S099")).any()


def test_po_quantity_exact_for_one_hand_checked_job(world):
    """A 1-unit job buys BOM kg x 1.04 (scrap) of each metal and one hardware kit."""
    tables, _ = world
    jobs = tables["jobs"].query("status == 'won' and quantity == 1")
    job = jobs.iloc[0]
    items = tables["items"].set_index("part_number")
    cfg = synth_erp.item_config(items.loc[job["part_number"]])
    m = cm.materials(cfg)
    lines = tables["purchase_orders"].query("job_id == @job.job_id").set_index("part_number")
    assert lines.loc["SHEET", "qty"] == round(m["sheet_kg"] * cm.SCRAP_FACTOR, 1)
    assert lines.loc[cm.hardware_kit(cfg), "qty"] == 1.0


def test_open_lines_are_exactly_those_arriving_after_today(world):
    tables, truth = world
    po = tables["purchase_orders"].merge(truth["po_truth"], on="po_number")
    open_ = po["received_date"].isna()
    assert (open_ == (po["true_arrival"] >= synth_erp.TODAY.strftime("%Y-%m-%d"))).all()


def test_revised_dates_only_on_late_lines_and_some_slips_are_silent(world):
    tables, truth = world
    po = tables["purchase_orders"].merge(truth["po_truth"], on="po_number")
    assert po.loc[po["slip_days"] == 0, "revised_date"].isna().all()
    late = po[po["slip_days"] > 0]
    assert late["revised_date"].isna().any() and late["revised_date"].notna().any()


def test_ship_dates_come_out_of_the_queue(world):
    tables, truth = world
    jobs = tables["jobs"].dropna(subset=["ship_date"]).set_index("job_id")
    true_ship = truth["job_truth"].set_index("job_id")["true_ship_date"]
    assert (jobs["ship_date"] == true_ship.loc[jobs.index]).all()


def test_actual_material_is_what_the_suppliers_charged(world):
    """Recompute 30 jobs' material cost exactly from their purchase-order prices, and check
    the index prices would NOT explain them (a single job can match the index by chance:
    cheaper copper and dearer steel cancelled out on the first job, mutation check)."""
    tables, _ = world
    jobs = tables["jobs"].dropna(subset=["actual_unit_cost"])
    jobs = jobs[~jobs["notes"].fillna("").str.contains("major")].head(30)
    items = tables["items"].set_index("part_number")
    prices = commodity.load_prices(7)
    index_explains = 0
    for _, job in jobs.iterrows():
        cfg = synth_erp.item_config(items.loc[job["part_number"]])
        index = dict(commodity.prices_on(prices, job["order_date"]))
        lines = tables["purchase_orders"].query("job_id == @job.job_id")
        paid = dict(zip(lines["part_number"], lines["unit_price"], strict=True))
        # PO prices are stored rounded to the cent, the cost from unrounded prices: the
        # true cost lies between the prices half a cent lower and higher (+ 1 cent rounding).
        low = {p: v - 0.005 for p, v in paid.items()}
        high = {p: v + 0.005 for p, v in paid.items()}
        q, actual = job["quantity"], job["actual_material_cost"]
        assert cm.material_cost(cfg, index, low) * q - 0.01 <= actual
        assert actual <= cm.material_cost(cfg, index, high) * q + 0.01
        from_index = cm.material_cost(cfg, index) * job["quantity"]
        index_explains += abs(job["actual_material_cost"] / from_index - 1) < 3e-3
    assert index_explains < len(jobs) / 3


def test_no_truth_column_reaches_the_erp(world):
    tables, truth = world
    hidden = {"on_time", "slip_days", "slip_cause", "true_arrival", "overtime_share",
              "labor_factor", "price_bias", "late_cause", "announced"}  # fmt: skip
    for name, table in tables.items():
        assert not hidden & set(table.columns), name


def test_same_seed_same_truth(world):
    _, truth = world
    _, again = synth_erp.build_world(seed=7, n_jobs=600, messy=False)
    for name in truth:
        pd.testing.assert_frame_equal(truth[name], again[name])


# --- Never again -----------------------------------------------------------------
def test_estimator_biases_do_not_depend_on_other_world_draws(monkeypatch):
    """Bug found in Step 4b: adding suppliers drew from the main random stream before
    the estimators were made, reshuffled their biases and moved the hit rate from 0.53 to
    0.36. The biases now have their own stream."""
    seen = []
    real = synth_erp.make_jobs

    def spy(rng, customers, catalog, prices, suppliers, biases, n_jobs):
        seen.append(np.array(biases))
        return real(rng, customers, catalog, prices, suppliers, biases, n_jobs)

    monkeypatch.setattr(synth_erp, "make_jobs", spy)
    synth_erp.build_world(seed=5, n_jobs=20, messy=False)
    real_suppliers = supply.make_suppliers

    def noisy_suppliers(rng, fake):
        rng.random(1000)  # a new world feature consuming random numbers
        return real_suppliers(rng, fake)

    monkeypatch.setattr(supply, "make_suppliers", noisy_suppliers)
    synth_erp.build_world(seed=5, n_jobs=20, messy=False)
    np.testing.assert_array_equal(seen[0], seen[1])


# --- Foundation on the new tables -----------------------------------------------
def test_foundation_quarantines_repeated_po_lines_and_reviews_unknown_suppliers(messy):
    result = clean.run(messy, CONTRACT)
    q = result.quarantine
    repeated = q[(q["table"] == "purchase_orders") & (q["reason"] == "repeated primary key")]
    assert len(repeated) == messy["purchase_orders"]["po_number"].duplicated().sum() > 0
    review = result.review_queue
    orphans = review[(review["table"] == "purchase_orders")]
    assert set(orphans["detail"]) == {"supplier_id=S099 not in suppliers"}
    assert len(orphans) == (messy["purchase_orders"]["supplier_id"] == "S099").sum()
    assert result.tables["purchase_orders"]["po_number"].is_unique


# --- check-world helpers on hand-built tables -----------------------------------------
def tiny_tables() -> dict:
    """Three won jobs on one part with 2 h per unit on WC-TEST (10 h a week)."""
    jobs = pd.DataFrame(
        {
            "job_id": ["A", "B", "C"],
            "part_number": ["P", "P", "P"],
            "quantity": [5, 1, 2],
            "status": ["won", "won", "won"],
            "order_date": ["2024-01-01", "2024-01-10", "2024-02-01"],
            "ship_date": ["2024-01-20", None, "2024-03-01"],
        }
    )
    routings = pd.DataFrame(
        {"part_number": ["P"], "work_center": ["WC-TEST"], "labor_hours": [2.0]}
    )
    work_centers = pd.DataFrame({"wc_id": ["WC-TEST"], "weekly_hours": [10.0]})
    return {"jobs": jobs, "routings": routings, "work_centers": work_centers}


def test_backlog_counts_only_earlier_orders_not_yet_shipped():
    """B (ordered Jan 10) sees A open (10 h = 1 week). C (Feb 1) sees B only: A shipped
    Jan 20, B is still open (blank ship date) -> 2 h = 0.2 week."""
    backlog = world_check.backlog_at_order(tiny_tables())["backlog_WC-TEST"]
    assert backlog.to_dict() == {"A": 0.0, "B": 1.0, "C": pytest.approx(0.2)}


def test_on_time_uses_the_original_promise_and_drops_disruptions():
    po = pd.DataFrame(
        {
            "po_number": ["1", "2", "3", "4"],
            "supplier_id": ["S1", "S1", "S2", "S2"],
            "promised_date": ["2024-01-10"] * 4,
            # 2 is late but announced: still late against the original promise.
            "revised_date": [None, "2024-01-15", None, None],
            "received_date": ["2024-01-09", "2024-01-15", "2024-01-30", None],
        }
    )
    truth = pd.DataFrame(
        {
            "po_number": ["1", "2", "3", "4"],
            "slip_days": [0, 5, 20, 0],
            "slip_cause": ["none", "supplier late", "disruption", "none"],
        }
    )
    result = world_check.on_time({"purchase_orders": po}, {"po_truth": truth})
    assert result["pooled"] == 0.5 and result["n"] == 2  # line 3 disruption, 4 still open
    assert result["silent_share_of_slips"] == 0.5


def test_invariants_catch_a_ship_before_order(world):
    tables, truth = world
    broken = {**tables, "jobs": tables["jobs"].copy()}
    i = broken["jobs"].index[broken["jobs"]["ship_date"].notna()][0]
    broken["jobs"].loc[i, "ship_date"] = "2000-01-01"
    assert not world_check.invariants(broken, truth)["ship_after_order"]


def test_oracle_refuses_truth_from_another_seed(tmp_data_dir):
    """Never again (audit R3): the oracle read whatever truth file was on disk."""
    import importlib

    from quote_desk import config
    from quote_desk.evals import forge_oracle

    importlib.reload(forge_oracle)
    _, truth = synth_erp.build_world(seed=3, n_jobs=60, messy=False)
    synth_erp.write_erp(truth, config.TRUTH_DB)
    forge_oracle.hidden_truth(3)  # the right seed loads
    with pytest.raises(ValueError, match="seed 3"):
        forge_oracle.hidden_truth(42)
