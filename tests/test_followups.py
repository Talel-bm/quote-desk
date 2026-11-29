"""Step 8b-lite: the business clock, follow-ups and expiry (memo 1.3)."""

from datetime import date, datetime, timedelta

import pytest
from fakes import fake_deps

from quote_desk.core.clock import FixedClock, SimClock
from quote_desk.services import inbox
from quote_desk.services.rfq import submit_rfq
from quote_desk.services.timeline import advance, decide_followup, followup_summary
from quote_desk.services.worker import run_once
from quote_desk.storage import projections
from quote_desk.storage.db import connect
from quote_desk.storage.events import verify_chain
from quote_desk.workforce.followup import QuoteFacts, due
from quote_desk.workforce.policy import Principal, decide

NOW = datetime(2026, 11, 20, 9)


def facts(**kw) -> QuoteFacts:
    base = dict(quote_id="Q-1", customer="Acme", recipient="b@acme.com", status="sent",
                sent_at=NOW, valid_until=date(2026, 12, 20), followed_up=False)  # fmt: skip
    return QuoteFacts(**(base | kw))


def test_a_sent_quote_gets_one_follow_up_after_seven_days():
    assert due([facts()], NOW + timedelta(days=6)) == []
    (action,) = due([facts()], NOW + timedelta(days=7))
    assert action.kind == "followup" and "7 days" in action.reason
    assert due([facts(followed_up=True)], NOW + timedelta(days=9)) == []


def test_quotes_past_their_validity_expire_unless_decided_otherwise():
    later = datetime(2026, 12, 21, 9)
    assert [a.kind for a in due([facts()], later)] == ["expire"]
    assert [a.kind for a in due([facts(status="pending", sent_at=None)], later)] == ["expire"]
    assert due([facts(status="rejected")], later) == []
    assert due([facts(status="expired")], later) == []


def test_agents_can_never_send_a_follow_up():
    ctx = {"margin": 0.3, "total": 1000.0, "flag_count": 0, "range_width": 0.2}
    policy = fake_deps().policy
    assert not decide(
        policy, Principal(kind="agent", role="followup"), "followup.approve_send", ctx
    ).allowed
    assert decide(
        policy, Principal(kind="human", role="estimator"), "followup.approve_send", ctx
    ).allowed


@pytest.fixture
def sent_quote(tmp_path):
    """One quote approved and sent on 2026-11-20, one left pending."""
    conn, deps = connect(tmp_path / "app.sqlite"), fake_deps()
    deps.clock = SimClock(FixedClock(NOW))
    submit_rfq(conn, "buyer@acme.com", "RFQ", "2 x 75 kva copper transformer", deps.clock)
    submit_rfq(conn, "buyer@acme.com", "RFQ", "75 kva aluminum transformer", deps.clock)
    while run_once(conn, deps):
        pass
    inbox.decide_quote(conn, "Q-0001", "approved", "estimator", deps.policy, deps.clock,
                       inbox.version(conn, "Q-0001"))  # fmt: skip
    return conn, deps


def test_a_week_later_the_agent_drafts_a_follow_up_and_a_person_sends_it(sent_quote):
    conn, deps = sent_quote
    result = advance(conn, deps.clock, 8)
    assert result["business_date"] == "2026-11-28"
    assert [(a["kind"], a["quote_id"]) for a in result["actions"]] == [("followup", "Q-0001")]
    item = next(i for i in inbox.inbox(conn) if i["quote_id"] == "Q-0001")
    assert item["bucket"] == "followup"
    assert advance(conn, deps.clock, 1)["actions"] == []  # never twice

    decide_followup(conn, "Q-0001", "approved", "estimator", deps.policy, deps.clock)
    assert len(inbox.outbox(conn)) == 2  # the quote, then the follow-up
    assert followup_summary(conn) == {"drafted": 1, "sent": 1, "rejected": 0}
    with pytest.raises(inbox.NotAllowed):  # nothing left to decide
        decide_followup(conn, "Q-0001", "approved", "estimator", deps.policy, deps.clock)


def test_a_month_later_both_quotes_have_expired(sent_quote):
    conn, deps = sent_quote
    result = advance(conn, deps.clock, 31)
    assert {(a["kind"], a["quote_id"]) for a in result["actions"]} == {
        ("expire", "Q-0001"),
        ("expire", "Q-0002"),
    }
    assert {i["bucket"] for i in inbox.inbox(conn)} == {"expired"}
    assert verify_chain(conn) is None
    live = projections.dump(conn)
    projections.rebuild(conn)
    assert projections.dump(conn) == live  # the screens are still just the log, replayed


def test_a_follow_up_for_an_expired_quote_cannot_be_sent(sent_quote):  # audit 8b #1
    conn, deps = sent_quote
    advance(conn, deps.clock, 8)  # follow-up drafted
    advance(conn, deps.clock, 31)  # then the quote expires
    with pytest.raises(inbox.NotAllowed, match="expired"):
        decide_followup(conn, "Q-0001", "approved", "estimator", deps.policy, deps.clock)
    assert len(inbox.outbox(conn)) == 1  # only the original quote


def test_an_expired_quote_cannot_be_approved_or_expire_twice(sent_quote):  # audit 8b #2
    conn, deps = sent_quote
    advance(conn, deps.clock, 31)  # Q-0002 was pending: it expires
    with pytest.raises(inbox.AlreadyDecided):
        inbox.decide_quote(
            conn,
            "Q-0002",
            "approved",
            "estimator",
            deps.policy,
            deps.clock,
            inbox.version(conn, "Q-0002"),
        )
    advance(conn, deps.clock, 1)
    expiries = conn.execute(
        "SELECT COUNT(*) FROM events WHERE type = 'quote.expired' AND stream = 'quote:Q-0002'"
    ).fetchone()[0]
    assert expiries == 1


def test_a_follow_up_decision_never_moves_an_expired_quote(sent_quote):  # audit 8b #3
    conn, deps = sent_quote
    advance(conn, deps.clock, 8)
    decide_followup(conn, "Q-0001", "rejected", "estimator", deps.policy, deps.clock)
    advance(conn, deps.clock, 31)
    bucket = next(i["bucket"] for i in inbox.inbox(conn) if i["quote_id"] == "Q-0001")
    assert bucket == "expired"
