"""Step 4d: the error ledger (every planted error, cell by cell) and per-kind scoring."""

import pandas as pd
import pytest

from quote_desk.evals import foundation_ledger as fl
from quote_desk.foundation import clean
from quote_desk.foundation.contracts.lakeshore_erp import CONTRACT
from quote_desk.generate import quebec, synth_erp


@pytest.fixture(scope="module")
def worlds():
    messy, truth = synth_erp.build_world(seed=7, n_jobs=600, messy=True)
    clean_tables, clean_truth = synth_erp.build_world(seed=7, n_jobs=600, messy=False)
    return messy, truth, clean_tables, clean_truth


def test_clean_world_has_no_ledger_and_messy_one_lists_every_kind(worlds):
    _, truth, _, clean_truth = worlds
    assert "ledger" not in clean_truth
    assert set(truth["ledger"]["kind"]) == set(synth_erp.DETECTED_BY)


def test_every_x10_typo_in_the_ledger_is_exactly_ten_times_off(worlds):
    messy, truth, clean_tables, _ = worlds
    typos = truth["ledger"].query("kind == 'x10_typo'")
    true = clean_tables["jobs"].set_index("job_id")["actual_unit_cost"]
    for _, e in typos.iterrows():
        ratio = float(e["corrupted"]) / true[e["key"]]
        assert ratio == pytest.approx(10, rel=0.01) or ratio == pytest.approx(0.1, rel=0.01)
        assert float(e["original"]) == true[e["key"]]


def test_ledger_blanks_are_exactly_the_cells_that_became_empty(worlds):
    """Independent of the ledger code: compare clean and messy jobs cell by cell."""
    messy, truth, clean_tables, _ = worlds
    for column in synth_erp.MISSING_COLUMNS["jobs"]:
        c = clean_tables["jobs"].set_index("job_id")[column]
        m = messy["jobs"].drop_duplicates("job_id").set_index("job_id")[column]
        rows = c.index.intersection(m.index)
        became_blank = set(rows[(c[rows].notna() & m[rows].isna()).to_numpy()])
        # cancelled jobs keep their cost columns; the x10 step never blanks
        ledger = truth["ledger"].query(
            "kind == 'blank_value' and table == 'jobs' and column == @column"
        )
        assert set(ledger["key"]) & set(rows) == became_blank  # quote copies: not in clean


def test_legacy_parts_name_their_true_product(worlds):
    messy, truth, _, _ = worlds
    items = messy["items"].set_index("part_number")
    fields = [f for f in synth_erp.TRANSFORMER_FIELDS]
    for _, e in truth["ledger"].query("kind == 'legacy_part_number'").iterrows():
        assert e["key"].startswith("L")
        legacy, true = items.loc[e["key"]], items.loc[e["original"]]
        assert legacy["product_family"] == true["product_family"]
        if legacy["product_family"] == "transformer":
            assert all(legacy[f] == true[f] for f in fields)


def test_adding_the_ledger_did_not_change_the_messy_tables(worlds):
    """The ledger is read off the tables; the mess (and its random draws) is unchanged."""
    messy, _, _, _ = worlds
    tables = synth_erp.build_world(seed=7, n_jobs=600, messy=False)[0]
    again = synth_erp.add_mess(tables, __import__("numpy").random.default_rng([7, 1]))
    for name in messy:
        pd.testing.assert_frame_equal(messy[name], again[name])


def test_foundation_handles_every_recoverable_planted_error(worlds):
    messy, truth, clean_tables, _ = worlds
    scores = fl.score(truth["ledger"], clean.run(messy, CONTRACT), clean_tables)
    for kind, s in scores.items():
        if kind != "kg_as_lb_and_blank":
            assert s["recall"] == 1.0, (kind, s)


def test_a_missed_typo_lowers_its_recall(worlds):
    """The scorer is not a tautology: hide one typo from the review queue."""
    messy, truth, clean_tables, _ = worlds
    result = clean.run(messy, CONTRACT)
    typo = truth["ledger"].query("kind == 'x10_typo'")["key"].iloc[0]
    result.review_queue = result.review_queue[result.review_queue["key"] != typo]
    assert fl.score(truth["ledger"], result, clean_tables)["x10_typo"]["recall"] < 1.0


def test_lb_and_blank_on_one_cell_is_scored_apart():
    ledger = pd.DataFrame(
        [
            {"kind": "kg_recorded_as_lb", "table": "boms", "key": "P|1"},
            {"kind": "blank_value", "table": "boms", "key": "P|1"},
            {"kind": "kg_recorded_as_lb", "table": "boms", "key": "P|2"},
        ]  # fmt: skip
    )
    assert fl.unrecoverable(ledger).tolist() == [True, False, False]


# --- Québec: the two new kinds -----------------------------------------------------------
@pytest.fixture(scope="module")
def qc():
    return quebec.build()


def test_usd_orders_are_priced_in_dollars(qc):
    tables, truth = qc
    c = tables["commandes"].drop_duplicates("no_commande").set_index("no_commande")
    usd = truth["planted"]["usd_orders"]
    assert usd and set(c.index[c["devise"] == "USD"]) == set(usd)
    cad = c[c["devise"] == "CAD"]
    ratio = (c.loc[usd, "prix_unitaire_cad"] / c.loc[usd, "cout_reel_cad"]).dropna()
    assert ratio.between(0.8, 2.0).all()  # price and cost converted together
    assert c.loc[usd, "prix_unitaire_cad"].median() < cad["prix_unitaire_cad"].median() * 2


def test_late_entries_are_typed_months_after_the_quote(qc):
    tables, truth = qc
    c = tables["commandes"].drop_duplicates("no_commande").set_index("no_commande")
    lag = (pd.to_datetime(c["date_saisie"]) - pd.to_datetime(c["date_soumission"])).dt.days
    late = truth["planted"]["late_entries"]
    assert (lag[late] >= 60).all() or (pd.to_datetime(c.loc[late, "date_saisie"]) ==
                                       pd.Timestamp("2026-11-20")).any()  # fmt: skip
    assert (lag.drop(late) <= 5).all()


def test_quebec_ledger_lists_every_planted_error(qc):
    _, truth = qc
    kinds = pd.Series([r["kind"] for r in truth["ledger"]]).value_counts().to_dict()
    planted = truth["planted"]
    assert kinds == {
        "blank_value": len(planted["blank_prices"]), "repeated_order": 1, "unknown_client": 1,
        "currency_mix": len(planted["usd_orders"]), "late_entry": len(planted["late_entries"]),
    }  # fmt: skip
