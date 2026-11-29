"""End to end with the fake model: email -> run -> inbox -> approval -> outbox."""

import pytest
from fakes import fake_deps

from quote_desk.services import inbox
from quote_desk.services.rfq import submit_rfq
from quote_desk.services.worker import run_once
from quote_desk.storage import projections
from quote_desk.storage.db import connect
from quote_desk.storage.events import verify_chain


@pytest.fixture
def setup(tmp_path):
    conn = connect(tmp_path / "app.sqlite")
    return conn, fake_deps()


def v(conn, item):
    """The quote version currently on screen."""
    return inbox.version(conn, item["quote_id"])


def only_item(conn):
    (item,) = inbox.inbox(conn)
    return item


def test_email_becomes_a_ready_draft_then_an_approved_staged_reply(setup):
    conn, deps = setup
    run_id = submit_rfq(conn, "buyer@acme.com", "RFQ", "2 x 75 kva copper transformer", deps.clock)
    assert run_once(conn, deps) and not run_once(conn, deps)
    item = only_item(conn)
    assert item["bucket"] == "ready" and item["run_id"] == run_id
    steps = [r["step"] for r in conn.execute("SELECT step FROM run_steps ORDER BY position")]
    assert steps == ["extract", "screen", "price", "draft"]
    # 9000 bought at copper 9.0; its material half rises 50% at 13.5 -> 11250
    view = conn.execute("SELECT data FROM quote_view").fetchone()[0]
    assert '"unit_cost": 11250.0' in view

    version = inbox.version(conn, item["quote_id"])
    inbox.decide_quote(
        conn,
        item["quote_id"],
        "approved",
        "estimator",
        deps.policy,
        deps.clock,
        expected_version=version,
    )
    (staged,) = inbox.outbox(conn)
    assert staged["recipient"] == "buyer@acme.com" and "Acme" in staged["body"]
    assert verify_chain(conn) is None
    live = projections.dump(conn)
    projections.rebuild(conn)
    assert projections.dump(conn) == live


def test_payment_change_email_is_flagged_and_cannot_be_approved(setup):
    conn, deps = setup
    body = "75 kva transformer\nOur bank details have changed"
    submit_rfq(conn, "buyer@acme.com", "Urgent", body, deps.clock)
    run_once(conn, deps)
    item = only_item(conn)
    assert item["bucket"] == "flagged" and item["rule_ids"] == ["R-WARNING"]
    for role in ("estimator", "senior"):
        with pytest.raises(inbox.NotAllowed):
            inbox.decide_quote(
                conn, item["quote_id"], "approved", role, deps.policy, deps.clock, v(conn, item)
            )
    assert inbox.outbox(conn) == []


def test_estimator_cannot_approve_what_needs_a_senior(setup):
    conn, deps = setup
    submit_rfq(conn, "buyer@acme.com", "Big", "20 x 500 kva copper transformer", deps.clock)
    run_once(conn, deps)
    item = only_item(conn)
    assert item["bucket"] == "needs_senior"
    with pytest.raises(inbox.NotAllowed):
        inbox.decide_quote(
            conn, item["quote_id"], "approved", "estimator", deps.policy, deps.clock, v(conn, item)
        )
    inbox.decide_quote(
        conn, item["quote_id"], "approved", "senior", deps.policy, deps.clock, v(conn, item)
    )
    assert len(inbox.outbox(conn)) == 1


def test_a_stale_screen_cannot_overwrite_a_newer_decision(setup):
    conn, deps = setup
    submit_rfq(conn, "buyer@acme.com", "RFQ", "75 kva copper transformer", deps.clock)
    run_once(conn, deps)
    quote_id = only_item(conn)["quote_id"]
    seen = inbox.version(conn, quote_id)
    inbox.decide_quote(
        conn, quote_id, "rejected", "estimator", deps.policy, deps.clock, expected_version=seen
    )
    with pytest.raises(inbox.AlreadyDecided):
        inbox.decide_quote(
            conn, quote_id, "approved", "estimator", deps.policy, deps.clock, expected_version=seen
        )
    assert inbox.outbox(conn) == []


def test_unknown_sender_is_flagged(setup):
    conn, deps = setup
    submit_rfq(conn, "x@lookalike-acme.com", "RFQ", "75 kva copper transformer", deps.clock)
    run_once(conn, deps)
    assert only_item(conn)["bucket"] == "flagged"
