"""Use case: "what would have changed if this rule had been different?"

Before a policy change is approved, re-decide every quote already drafted, under the
current policy and under the candidate, from the facts recorded in the event log, and
list the quotes whose inbox bucket would change. Nothing is written: it is a preview
(the scenario idea from the research: convey the consequences before the change).
"""

import sqlite3

from quote_desk.storage.events import read_after
from quote_desk.workforce.policy import Policy, bucket
from quote_desk.workforce.quote import margin_of


def drafted_contexts(conn: sqlite3.Connection) -> dict[str, dict]:
    """The latest draft of each quote, as the facts the policy decides on."""
    latest: dict[str, dict] = {}
    flags: dict[str, list] = {}
    position = 0
    while batch := read_after(conn, position):
        for event in batch:
            p = event.payload
            if event.type == "quote.drafted":
                latest[p["quote_id"]] = {
                    "customer": p["customer"],
                    "margin": margin_of(p["lines"], p["total"]),
                    "total": p["total"],
                    "range_width": p.get("range_width", 1.0),
                }
            elif event.type == "policy.decided":
                flags[p["quote_id"]] = p["flags"]
        position = batch[-1].position
    for quote_id, ctx in latest.items():
        ctx["flag_count"] = len(flags.get(quote_id, []))
    return latest


def with_value(policy: Policy, rule_id: str, value: float) -> Policy:
    """A copy of the policy where one rule's threshold is `value`."""
    candidate = policy.model_copy(deep=True)
    rule = next((r for r in candidate.rules if r.id == rule_id), None)
    if rule is None or len(rule.when) != 1:
        raise ValueError(f"{rule_id} has no single threshold to change")
    rule.when[0].value = value
    return candidate


def simulate(conn: sqlite3.Connection, policy: Policy, rule_id: str, value: float) -> dict:
    """Quotes whose bucket would change if `rule_id`'s threshold were `value`."""
    candidate = with_value(policy, rule_id, value)
    changes = []
    contexts = drafted_contexts(conn)
    for quote_id, ctx in sorted(contexts.items()):
        facts = {k: ctx[k] for k in ("margin", "total", "flag_count", "range_width")}
        now, _ = bucket(policy, facts)
        then, why = bucket(candidate, facts)
        if now != then:
            changes.append({"quote_id": quote_id, "customer": ctx["customer"], "from": now,
                            "to": then, "reasons": why.reasons})  # fmt: skip
    return {"rule_id": rule_id, "value": value, "checked": len(contexts), "changes": changes}
