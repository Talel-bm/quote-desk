"""The acquired plant's workbook: the Excel reader and onboarding it from scratch."""

import pandas as pd
import pytest

from quote_desk import config
from quote_desk.foundation.load import header_row, load_source
from quote_desk.generate import quebec


def test_the_header_row_is_found_below_title_and_blank_lines():
    raw = pd.DataFrame([["ERP export of 2026-11-20", None, None], [None, None, None],
                        ["no_client", "nom", "segment"], ["QC-1", "Acme", "OEM"]])  # fmt: skip
    assert header_row(raw.dropna(how="all").reset_index(drop=True)) == 1


@pytest.mark.parametrize(
    ("rows", "expected"),
    [  # audit 4a: each of these picked the wrong row before
        ([["Export", "2026-11-20", None], ["no", "nom", "segment"], ["1", "Acme", "OEM"]], 1),
        ([["id", "name", None, None, "price"], ["1", "Acme", "x", "y", "9.5"]], 0),
        ([["a title only"], ["1"], ["2"]], 0),  # nothing better: row 0
    ],
)
def test_header_detection_on_awkward_sheets(rows, expected):
    assert header_row(pd.DataFrame(rows)) == expected


def test_the_workbook_reads_back_as_three_tables_with_their_french_headers(tmp_path):
    tables, truth = quebec.build()
    path = quebec.write(tables, truth, tmp_path)
    loaded = load_source(path)
    assert set(loaded) == {"clients", "articles", "commandes"}
    assert list(loaded["commandes"].columns) == list(tables["commandes"].columns)
    assert len(loaded["commandes"]) == len(tables["commandes"])
    assert (tmp_path / "truth" / "quebec.json").exists()


def test_the_answer_key_matches_the_planted_mess():
    tables, truth = quebec.build()
    orders = tables["commandes"]
    assert orders["no_commande"].duplicated().sum() == 1  # the repeated order
    assert truth["planted"]["repeated_order"] in set(
        orders.loc[orders["no_commande"].duplicated(), "no_commande"]
    )
    assert (orders["no_client"] == "QC-CL-999").sum() >= 1  # the unknown client
    assert len(truth["shared_clients"]) == quebec.N_SHARED
    again = quebec.build()[0]
    assert all(t.equals(again[k]) for k, t in tables.items())  # same seed, same workbook


@pytest.mark.skipif(not config.FOUNDATION_DB.exists(), reason="run generate + clean first")
def test_onboarding_from_scratch_recovers_the_structure_and_catches_the_mess(tmp_path):
    from quote_desk.evals.onboarding import score

    tables, truth = quebec.build()
    result = score(quebec.write(tables, truth, tmp_path).parent)
    assert (result["keys_right"], result["links_right"]) == (3, 2)
    assert result["repeated_order_quarantined"] and result["orphan_order_in_review"]
    assert result["blank_prices_left_for_forge"] == result["blank_prices_planted"] == 6
    assert result["shared_clients"]["right"] == result["shared_clients"]["true"]
