"""Use case: move the business clock forward, and let the follow-up agent work.

    POST /api/clock/advance {days}     (the demo's "a week passes" button)

Each advance is an event; then the agent (`workforce.followup.due`) looks at every quote's
facts, read from the event log, and drafts follow-ups or expires quotes. A follow-up is
sent only after a person approves it under the authority policy (memo 1.3).
"""

import sqlite3
from datetime import date, datetime

from quote_desk.core.clock import Clock, SimClock
from quote_desk.core.events import NewEvent
from quote_desk.services.inbox import NotAllowed, quote_facts
from quote_desk.storage.db import transaction
from quote_desk.storage.events import append, read_after, read_stream
from quote_desk.workforce.followup import QuoteFacts, due, followup_text
from quote_desk.workforce.policy import Policy, Principal, decide
from quote_desk.workforce.quote import margin_of


def load_offset(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT offset_days FROM business_clock WHERE id = 1").fetchone()[0])


def all_facts(conn: sqlite3.Connection) -> list[QuoteFacts]:
    """Every drafted quote's current state, rebuilt from its events."""
    quotes: dict[str, dict] = {}
    position = 0
    while batch := read_after(conn, position):
        for e in batch:
            p, q = e.payload, quotes.get(e.payload.get("quote_id", ""), None)
            if e.type == "quote.drafted":
                quotes[p["quote_id"]] = {
                    "customer": p["customer"],
                    "recipient": p["recipient"],
                    "status": "pending",
                    "sent_at": None,
                    "followed_up": False,
                    "valid_until": date.fromisoformat(p["valid_until"])
                    if p.get("valid_until")
                    else None,
                }
            elif q is None:
                continue
            elif e.type == "quote.decided" and q["status"] != "expired":
                q["status"] = "sent" if p["decision"] == "approved" else "rejected"
            elif e.type == "email.staged":
                q["sent_at"] = e.sim_at
            elif e.type == "followup.drafted":
                q["followed_up"] = True
            elif e.type == "quote.expired":
                q["status"] = "expired"
        position = batch[-1].position
    return [QuoteFacts(quote_id=k, **v) for k, v in quotes.items()]


def run_agent(conn: sqlite3.Connection, now: datetime) -> list[dict]:
    """Do everything that is due at `now`; return what was done.

    Must run inside a transaction: the facts it reads and the events it writes are one
    unit, so two overlapping advances cannot both draft the same follow-up (audit 8b #4).
    """
    facts = {q.quote_id: q for q in all_facts(conn)}
    done = []
    for action in due(list(facts.values()), now):
        q = facts[action.quote_id]
        if action.kind == "expire":
            event = NewEvent(
                stream=f"quote:{q.quote_id}",
                type="quote.expired",
                actor="agent:followup",
                sim_at=now,
                payload={"quote_id": q.quote_id, "reason": action.reason},
            )
        else:
            event = NewEvent(
                stream=f"quote:{q.quote_id}",
                type="followup.drafted",
                actor="agent:followup",
                sim_at=now,
                payload={
                    "quote_id": q.quote_id,
                    "recipient": q.recipient,
                    "body": followup_text(q),
                    "reason": action.reason,
                },
            )
        append(conn, [event])  # inside the caller's transaction
        done.append({"kind": action.kind, "quote_id": q.quote_id, "reason": action.reason})
    return done


def advance(conn: sqlite3.Connection, clock: SimClock, days: int) -> dict:
    """Move the business date forward `days`, record it, and let the agent work."""
    with transaction(conn):
        conn.execute(
            "UPDATE business_clock SET offset_days = offset_days + ? WHERE id = 1", (days,)
        )
        clock.offset_days = load_offset(conn)
        now = clock.now()
        append(
            conn,
            [
                NewEvent(
                    stream="clock",
                    type="clock.advanced",
                    actor="user:demo",
                    sim_at=now,
                    payload={"days": days, "business_date": now.date().isoformat()},
                )
            ],
        )
        actions = run_agent(conn, now)
    return {"business_date": now.date().isoformat(), "actions": actions}


def followup_summary(conn: sqlite3.Connection) -> dict[str, int]:
    """Follow-ups drafted vs approved and sent: the 'follow-up completion' metric."""
    counts = {"drafted": 0, "sent": 0, "rejected": 0}
    for (decision,) in conn.execute(
        "SELECT json_extract(payload, '$.decision') FROM events WHERE type = 'followup.decided'"
    ):
        counts["sent" if decision == "approved" else "rejected"] += 1
    counts["drafted"] = conn.execute(
        "SELECT COUNT(*) FROM events WHERE type = 'followup.drafted'"
    ).fetchone()[0]
    return counts


def decide_followup(
    conn: sqlite3.Connection,
    quote_id: str,
    decision: str,
    role: str,
    policy: Policy,
    clock: Clock,
) -> int:
    """A person approves (outbox) or rejects a drafted follow-up; the policy decides who may."""
    stream = f"quote:{quote_id}"
    with transaction(conn):
        events = read_stream(conn, stream)
        drafts = [e for e in events if e.type == "followup.drafted"]
        if drafts and any(
            e.type == "quote.expired" and e.position > drafts[-1].position for e in events
        ):
            raise NotAllowed("the quote expired: its follow-up can no longer be sent")
        if not drafts or any(
            e.type == "followup.decided" for e in events if e.position > drafts[-1].position
        ):
            raise NotAllowed("no follow-up waiting for a decision")
        drafted, flags, _, _ = quote_facts(conn, quote_id)
        if decision == "approved":
            context = {
                "margin": margin_of(drafted["lines"], drafted["total"]),
                "total": drafted["total"],
                "flag_count": len(flags),
                "range_width": drafted.get("range_width", 1.0),
            }
            verdict = decide(
                policy, Principal(kind="human", role=role), "followup.approve_send", context
            )
            if not verdict.allowed:
                raise NotAllowed("; ".join(verdict.reasons) or "no rule permits this")
        (event,) = append(
            conn,
            [
                NewEvent(
                    stream=stream,
                    type="followup.decided",
                    actor=f"user:{role}",
                    sim_at=clock.now(),
                    payload={"quote_id": quote_id, "decision": decision},
                )
            ],
        )
        if decision == "approved":
            draft = drafts[-1].payload
            conn.execute(
                "INSERT INTO outbox (key, quote_id, approval_position, draft_position,"
                " recipient, body)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    f"{quote_id}:followup:{drafts[-1].position}",
                    quote_id,
                    event.position,
                    drafts[-1].position,
                    draft["recipient"],
                    draft["body"],
                ),
            )
    return event.position
