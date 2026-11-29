"""The follow-up agent: what a quote needs as days pass (pure; memo 1.3).

Coordinating work over time, the fourth autonomy level: nobody asks the agent to act.
When the business clock moves, it looks at every quote and decides:
- a quote SENT 7 or more days ago, with no follow-up yet, gets a follow-up draft, which
  a person approves before it is sent;
- a quote past its validity date that was never accepted expires (a pending draft or a
  sent quote): it is no longer offered at that price.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

FOLLOW_UP_AFTER = timedelta(days=7)  # memo 1.3


@dataclass(frozen=True)
class QuoteFacts:
    quote_id: str
    customer: str
    recipient: str
    status: str  # "pending" | "sent" | "rejected" | "expired"
    sent_at: datetime | None
    valid_until: date | None
    followed_up: bool


@dataclass(frozen=True)
class Action:
    kind: str  # "followup" | "expire"
    quote_id: str
    reason: str


def due(quotes: list[QuoteFacts], now: datetime) -> list[Action]:
    """Everything the agent should do now, in a stable order (expiry first)."""
    actions = []
    for q in sorted(quotes, key=lambda q: q.quote_id):
        if q.status in ("pending", "sent") and q.valid_until and now.date() > q.valid_until:
            actions.append(
                Action("expire", q.quote_id, f"prices were valid until {q.valid_until} (memo 1.3)")
            )
            continue
        if (
            q.status == "sent"
            and q.sent_at
            and not q.followed_up
            and now - q.sent_at >= FOLLOW_UP_AFTER
        ):
            days = (now - q.sent_at).days
            actions.append(
                Action(
                    "followup",
                    q.quote_id,
                    f"no reply {days} days after the quote was sent (memo 1.3)",
                )
            )
    return actions


def followup_text(q: QuoteFacts) -> str:
    """A short, polite follow-up from a template (no model writes customer text here)."""
    sent = q.sent_at.date().isoformat() if q.sent_at else "recently"
    valid = f" Prices are valid until {q.valid_until.isoformat()}." if q.valid_until else ""
    return (
        f"Hello {q.customer},\n\nWe wanted to follow up on our quotation {q.quote_id}, sent on "
        f"{sent}.{valid} Do you have any questions, or would you like us to adjust anything?\n\n"
        "Best regards,\nLakeshore Group quote desk"
    )
