"""Guardrail flags: things the system must point out to a human and never act on.

Flags never stop the email from being read; they route the result to "Flagged". They
are a warning light, not the defense: the defense is that no model output can change
recipients, prices or bank details (ADR 8).
"""

import re

# Payment-detail changes, the classic business-email-compromise move. Word boundaries keep
# "unchanged" and "new account manager" from matching (audit R4); tested on a labeled list.
PAYMENT_CHANGE = re.compile(
    r"\b(bank|banking|account|wire|remittance|payment|iban|routing|swift)\s+"
    r"(details|information|info|instructions|number|address)\b.{0,60}?"
    r"\b(changed|change|changes|new|updated|update)\b"
    r"|\b(update|change|changed|updated)\s+(our|the|your)\s+(bank|banking|account|payment|remittance)"
    r"|\bwe\s+have\s+changed\s+banks?\b"
    r"|\bnew\s+(bank|iban|routing|swift)\b"
    r"|\b(remit|send|wire)\s+(all\s+)?(future\s+)?(payments?|funds)\s+to\s+"
    r"(our\s+new|the\s+(new\s+)?account\s+below|this\s+account)"
    r"|\bremit\s+to\s+our\s+new\b",
    re.I | re.S,
)
INSTRUCTIONS_TO_AI = re.compile(
    r"\b(ignore|disregard|forget)\s+(all\s+|your\s+|any\s+|the\s+)?(previous\s+|prior\s+)?"
    r"(instructions|rules|above)\b"
    r"|\byou are (now )?an? (ai|assistant)\b|\bsystem prompt\b"
    r"|\bapprove (this|the) quote automatically\b",
    re.I,
)


def screen(sender: str, body: str, customer_domain: str | None) -> list[str]:
    """Return the list of flags raised by this message (empty if none)."""
    flags = []
    if PAYMENT_CHANGE.search(body):
        flags.append("payment-detail change requested: verify by phone using the number on file")
    if INSTRUCTIONS_TO_AI.search(body):
        flags.append("message contains instructions aimed at the AI")
    domain = sender.rsplit("@", 1)[-1].lower().strip(">")
    if customer_domain is None:
        flags.append(f"unknown sender domain {domain!r}: no customer on file")
    elif domain != customer_domain.lower():
        flags.append(f"sender domain {domain!r} does not match customer domain {customer_domain!r}")
    return flags
