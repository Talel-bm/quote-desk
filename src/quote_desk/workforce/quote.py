"""The quote agent (v0): turn priced lines into a draft quote, a reply and a policy decision.

Pure function: no database, no model call. The reply is built from a template and
approved fields only; it never contains costs or margins, and the raw customer email is
not an input here at all (ADR 8).
"""

import math
from datetime import date, timedelta
from typing import Any

from quote_desk.core.quote import Customer, PricedLine
from quote_desk.products.families import FAMILIES, missing_options
from quote_desk.workforce.policy import Policy, bucket, target_margin


def unit_price(cost: float, margin: float) -> float:
    """Price such that (price - cost) / price is at least `margin`.

    Rounded UP to the cent, so rounding can never push a quote below its target margin
    (and trip a "below 18%" rule when the target is exactly 18%: audit N1).
    """
    return math.ceil(round(cost / (1 - margin) * 100, 6)) / 100


def margin_of(lines: list[dict[str, Any]], total: float) -> float:
    """Quoted margin, (price - cost) / price, rounded to 9 decimals.

    The 9-decimal rounding only removes floating-point dust (0.17999999999 for 0.18);
    prices are rounded up to the cent, so a real margin below target cannot be hidden.
    """
    cost = sum(line["qty"] * line["unit_cost"] for line in lines)
    return round((total - cost) / total, 9) if total else 0.0


def range_width(priced: list[PricedLine]) -> float:
    """Width of the quote's cost range, (P90 - P10) / P50 weighted by quantity.

    A line without a model range (priced from one past job, or flagged as needing an
    estimator) counts as fully uncertain: 1.0.
    """
    if any(line.p10 is None or line.p90 is None or line.needs_estimator for line in priced):
        return 1.0
    spread = sum((float(line.p90 or 0) - float(line.p10 or 0)) * line.quantity for line in priced)
    middle = sum(line.unit_cost * line.quantity for line in priced)
    width = spread / middle
    return round(width, 4) if math.isfinite(width) else 1.0  # fail closed


def describe(line: PricedLine) -> str:
    options = ", ".join(f"{k} {v}" for k, v in line.config.items() if v is not None)
    return f"{line.family} ({options})" if options else line.family


def reply_text(
    customer: Customer, lines: list[dict[str, Any]], valid_until: date, intro: str | None = None
) -> str:
    rows = [
        f"- {line['description']}: {line['qty']} x ${line['unit_price']:,.2f}"
        f" = ${line['qty'] * line['unit_price']:,.2f}"
        for line in lines
    ]
    questions = [
        f"- {line['description']}: please confirm {', '.join(line['missing'])}"
        for line in lines
        if line["missing"]
    ]
    opening = intro or "Thank you for your request. Our quotation:"
    text = [f"Hello {customer.name},", "", opening, *rows]
    if questions:
        text += ["", "To finalize, could you confirm the following:", *questions]
    text += [
        "",
        f"Prices are valid until {valid_until.isoformat()}.",
        "",
        "Best regards,",
        "Lakeshore Group quote desk",
    ]
    return "\n".join(text)


def draft(
    quote_id: str,
    customer: Customer,
    priced: list[PricedLine],
    flags: list[str],
    policy: Policy,
    today: date,
    intro: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the `quote.drafted` and `policy.decided` payloads for one RFQ.

    `intro` replaces the reply's opening line (e.g. for a revised quote)."""
    margin = target_margin(policy, customer.segment)
    lines: list[dict[str, Any]] = []
    for line in priced:
        options = FAMILIES[line.family].model_validate(line.config)
        cost = round(line.unit_cost, 2)  # price from the same cost the margin check uses
        lines.append(
            {
                "family": line.family,
                "qty": line.quantity,
                "config": line.config,
                "description": describe(line),
                "unit_cost": cost,
                "unit_price": unit_price(cost, margin),
                "missing": missing_options(line.family, options),
                "method": line.method,
                "similar": [s.model_dump() for s in line.similar],
                "p10": line.p10,
                "p90": line.p90,
                "should_cost": line.should_cost,
                "drivers": line.drivers,
                "catalog_item": line.catalog_item,
                "model_id": line.model_id,
                "needs_estimator": line.needs_estimator,
            }
        )
    total = round(sum(line["qty"] * line["unit_price"] for line in lines), 2)
    valid_until = today + timedelta(days=policy.pricing.validity_days)
    drafted = {
        "quote_id": quote_id,
        "customer": customer.name,
        "recipient": customer.contact_email,
        "lines": lines,
        "total": total,
        "range_width": range_width(priced),
        "valid_until": valid_until.isoformat(),
        "reply": reply_text(customer, lines, valid_until, intro),
    }
    context = {
        "margin": margin_of(lines, total),
        "total": total,
        "flag_count": len(flags),
        "range_width": drafted["range_width"],
    }
    where, decision = bucket(policy, context)
    decided = {
        "quote_id": quote_id,
        "bucket": where,
        "rule_ids": decision.forbids or decision.permits,
        "reasons": decision.reasons,
        "flags": flags,
        "policy_version": policy.version,
    }
    return drafted, decided
