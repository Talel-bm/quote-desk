"""Repricing after a metal move, and simulating a policy change on past drafts."""

import pytest
from fakes import fake_deps

from quote_desk import config
from quote_desk.services.policy_sim import simulate, with_value
from quote_desk.services.rfq import submit_rfq
from quote_desk.services.worker import run_once
from quote_desk.storage.db import connect
from quote_desk.workforce.reprice import OpenQuote, assess, summarize


def quote(basis="firm", price=100.0, before=75.0, after=85.0) -> OpenQuote:
    return OpenQuote("Q-1", "C1", "TX-A", 2, price, basis, before, after)


def test_a_firm_quote_whose_margin_falls_under_the_floor_is_revised():
    result = assess(quote(after=85.0))  # margin 25% -> 15%
    assert result.action == "revise" and "below the 18% floor" in result.reason
    assert result.margin_before == pytest.approx(0.25) and result.margin_after == pytest.approx(
        0.15
    )


def test_a_firm_quote_still_above_the_floor_is_left_alone():
    assert assess(quote(after=80.0)).action == "keep"  # 20%: no one is bothered for nothing


def test_an_index_linked_quote_is_never_revised_even_if_its_margin_collapses():
    assert assess(quote(basis="index-linked", after=99.0)).action == "index-linked"


def test_summary_counts_every_quote_once():
    results = [assess(quote(after=a)) for a in (85.0, 80.0)] + [assess(quote(basis="x"))]
    counts = summarize(results)
    assert {k: counts[k] for k in ("checked", "revise", "keep", "index-linked")} == {
        "checked": 3,
        "revise": 1,
        "keep": 1,
        "index-linked": 1,
    }


def test_a_quote_the_move_did_not_touch_is_never_blamed_on_it():  # audit 8a bug 1
    untouched = assess(quote(before=90.0, after=90.0))  # an enclosure: margin 10% before and after
    assert untouched.action == "already below" and "not affected" in untouched.reason


def test_a_quote_already_revised_is_not_revised_again():  # audit 8a bug 2
    assert assess(quote(after=85.0), already_revised=True).action == "already revised"


def test_the_floor_comes_from_the_policy():  # audit 8a risk 4
    from quote_desk.services.reprice import margin_floor

    assert margin_floor(fake_deps().policy) == 0.18
    assert assess(quote(after=80.0), floor=0.25).action == "revise"  # 20% < a 25% floor


@pytest.fixture
def drafted(tmp_path):
    """Three drafts: ordinary, a big one (> $250k), and one with a bank-detail warning."""
    conn, deps = connect(tmp_path / "app.sqlite"), fake_deps()
    for body in (
        "2 x 75 kva copper transformer",
        "40 x 500 kva copper transformer",
        "75 kva transformer\nOur bank details have changed",
    ):
        submit_rfq(conn, "buyer@acme.com", "RFQ", body, deps.clock)
    while run_once(conn, deps):
        pass
    return conn, deps


def test_raising_the_value_limit_frees_the_big_quote_and_nothing_else(drafted):
    conn, deps = drafted
    result = simulate(conn, deps.policy, "R-BIG-VALUE", 10_000_000)
    assert result["checked"] == 3
    assert [(c["quote_id"], c["from"], c["to"]) for c in result["changes"]] == [
        ("Q-0002", "needs_senior", "ready")
    ]


def test_an_unchanged_threshold_changes_nothing(drafted):
    conn, deps = drafted
    assert simulate(conn, deps.policy, "R-BIG-VALUE", 250_000)["changes"] == []


def test_simulation_never_touches_the_real_policy_or_the_log(drafted):
    conn, deps = drafted
    before = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    simulate(conn, deps.policy, "R-LOW-MARGIN", 0.5)
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == before
    rule = next(r for r in deps.policy.rules if r.id == "R-LOW-MARGIN")
    assert rule.when[0].value == 0.18


def test_a_rule_without_a_threshold_cannot_be_simulated():
    with pytest.raises(ValueError):
        with_value(fake_deps().policy, "R-SEND-HUMAN", 1)


@pytest.mark.skipif(not (config.MODELS_DIR / "registry.json").exists(), reason="no trained model")
def test_repricing_the_real_open_book(tmp_path):
    from quote_desk.services import inbox
    from quote_desk.services.reprice import reprice
    from quote_desk.services.worker import load_pricer

    conn, deps = connect(tmp_path / "app.sqlite"), fake_deps()
    counts = reprice(conn, deps, load_pricer(), 0.12)
    actions = ("revise", "keep", "index-linked", "already below", "already revised")
    assert counts["checked"] == sum(counts[a] for a in actions)
    revised = {q["quote_id"] for q in counts["quotes"] if q["action"] == "revise"}
    assert {i["quote_id"] for i in inbox.inbox(conn)} == revised  # only revisions reach people
    for q in counts["quotes"]:
        if q["action"] == "index-linked":
            assert q["quote_id"] not in revised
    again = reprice(conn, deps, load_pricer(), 0.12)  # rerun: no duplicate revisions
    assert again["revise"] == 0 and again["already revised"] == counts["revise"]
    assert {i["quote_id"] for i in inbox.inbox(conn)} == revised


@pytest.mark.skipif(not (config.MODELS_DIR / "registry.json").exists(), reason="no trained model")
def test_no_copper_move_means_no_revision(tmp_path):  # audit 8a bug 1: +0% drafted 7
    from quote_desk.services.reprice import reprice
    from quote_desk.services.worker import load_pricer

    conn, deps = connect(tmp_path / "app.sqlite"), fake_deps()
    assert reprice(conn, deps, load_pricer(), 0.0)["revise"] == 0


@pytest.mark.skipif(not (config.MODELS_DIR / "registry.json").exists(), reason="no trained model")
def test_copper_moves_costs_through_should_cost_only():  # audit 8a risk 3
    from quote_desk.forge.serve import price_part
    from quote_desk.forge.should_cost import shock, should_cost
    from quote_desk.foundation import read
    from quote_desk.services.worker import load_pricer

    pricer = load_pricer()
    part = read.table("open_quotes")["part_number"].iloc[0]
    rate = pricer.meta["facts"]["loaded_rate"]
    shocked = shock(pricer.plan, "copper", 0.12)
    sc_up = (
        should_cost(shocked, part, config.AS_OF, rate)["total"]
        / should_cost(pricer.plan, part, config.AS_OF, rate)["total"]
    )
    before = price_part(pricer, part, 2, None, config.AS_OF)["p50"]
    after = price_part(pricer, part, 2, None, config.AS_OF, plan=shocked)["p50"]
    assert after / before == pytest.approx(sc_up, rel=0.02)  # the model adds no trend effect
