"""Use case: a person approves or rejects a drafted quote.

The policy is checked again at decision time for the person acting (an estimator
cannot approve what needs a senior). An approval and its outbox row are written in the
same transaction, and the outbox row points at the approval event: there is no other
way into the outbox (ADR 5, ADR 8).
"""

import json
import sqlite3

from quote_desk.core.clock import Clock
from quote_desk.core.events import NewEvent
from quote_desk.storage.db import transaction
from quote_desk.storage.events import append, read_stream, stream_version
from quote_desk.workforce.policy import Policy, Principal, decide
from quote_desk.workforce.quote import margin_of


class NotAllowed(Exception):
    """The policy does not permit this person to take this action."""


class AlreadyDecided(Exception):
    """This draft already has a decision; a new draft is needed for a new one."""


def quote_facts(conn: sqlite3.Connection, quote_id: str) -> tuple[dict, list[str], int, bool]:
    """The latest draft, its warnings, its position in the log, and whether it is decided.

    A decision belongs to one draft: a later draft (e.g. after repricing) starts undecided.
    """
    drafted, flags, position, decided = None, [], 0, False
    for event in read_stream(conn, f"quote:{quote_id}"):
        if event.type == "quote.drafted":
            drafted, position, decided = event.payload, event.position, False
        elif event.type == "policy.decided":
            flags = event.payload["flags"]
        elif event.type in ("quote.decided", "quote.expired"):
            decided = True  # expired is final for this draft: a new draft is needed
    if drafted is None:
        raise KeyError(f"no draft for {quote_id}")
    return drafted, flags, position, decided


def decide_quote(
    conn: sqlite3.Connection,
    quote_id: str,
    decision: str,
    role: str,
    policy: Policy,
    clock: Clock,
    expected_version: int,
    reason: str = "",
) -> int:
    """Record an approval or rejection; on approval, stage the reply in the outbox.

    The recipient is the contact on the customer record (set when the draft was made).

    Returns the position of the decision event. `expected_version` is the quote
    version the person was looking at (required): if it changed meanwhile, nothing is
    written. A draft can be decided once; deciding it again raises AlreadyDecided.
    """
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be 'approved' or 'rejected'")
    stream = f"quote:{quote_id}"
    with transaction(conn):
        drafted, flags, draft_position, decided = quote_facts(conn, quote_id)
        if decided:
            raise AlreadyDecided(f"{quote_id} was already decided; nothing was changed")
        if decision == "approved":
            total = drafted["total"]
            context = {
                "margin": margin_of(drafted["lines"], total),
                "total": total,
                "flag_count": len(flags),
                "range_width": drafted["range_width"],
            }
            verdict = decide(
                policy, Principal(kind="human", role=role), "quote.approve_send", context
            )
            if not verdict.allowed or not drafted["recipient"]:
                raise NotAllowed(
                    "; ".join(verdict.reasons) or "no rule permits this, or no customer on file"
                )
        (event,) = append(
            conn,
            [
                NewEvent(
                    stream=stream,
                    type="quote.decided",
                    actor=f"user:{role}",
                    sim_at=clock.now(),
                    payload={
                        "quote_id": quote_id,
                        "decision": decision,
                        "reason": reason,
                        "draft_position": draft_position,
                    },
                )
            ],
            expect={stream: expected_version},
        )
        if decision == "approved":
            conn.execute(
                "INSERT INTO outbox (key, quote_id, approval_position, draft_position,"
                " recipient, body) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    f"{quote_id}:{draft_position}",
                    quote_id,
                    event.position,
                    draft_position,
                    drafted["recipient"],
                    drafted["reply"],
                ),
            )
            append(
                conn,
                [
                    NewEvent(
                        stream=stream,
                        type="email.staged",
                        actor="system:outbox",
                        sim_at=clock.now(),
                        causation=event.position,
                        payload={
                            "quote_id": quote_id,
                            "recipient": drafted["recipient"],
                            "approval_position": event.position,
                            "draft_position": draft_position,
                        },
                    )
                ],
            )
    return event.position


def version(conn: sqlite3.Connection, quote_id: str) -> int:
    return stream_version(conn, f"quote:{quote_id}")


def outbox(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM outbox ORDER BY approval_position")]


def inbox(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM inbox_items ORDER BY last_position DESC").fetchall()
    return [
        dict(r) | {"rule_ids": json.loads(r["rule_ids"]), "reasons": json.loads(r["reasons"])}
        for r in rows
    ]
