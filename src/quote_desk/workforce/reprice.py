"""Repricing open quotes when metal moves: which quotes now earn too little (pure).

A copper move changes what open quotes will cost to build. For each open quote:
- index-linked quotes adjust metal at shipment by contract: nothing to do;
- firm quotes keep their price, so their margin moves. Only those whose margin at the new
  cost falls below the floor (pricing memo 2.1: 18%) need a revised quote, which a person
  approves like any other. The rest are left alone: no one is bothered for nothing.
"""

from dataclasses import dataclass

MARGIN_FLOOR = 0.18  # memo 2.1: below this, a quote needs attention


@dataclass(frozen=True)
class OpenQuote:
    quote_id: str
    customer_id: str
    part_number: str
    quantity: int
    unit_price: float  # what the customer was quoted
    price_basis: str  # "firm" | "index-linked"
    cost_before: float  # expected unit cost at today's prices
    cost_after: float  # expected unit cost after the metal move


@dataclass(frozen=True)
class Assessment:
    quote: OpenQuote
    margin_before: float
    margin_after: float
    action: str  # "revise" | "keep" | "index-linked"
    reason: str


def margin(price: float, cost: float) -> float:
    return (price - cost) / price if price else 0.0


def assess(quote: OpenQuote, floor: float = MARGIN_FLOOR) -> Assessment:
    before = margin(quote.unit_price, quote.cost_before)
    after = margin(quote.unit_price, quote.cost_after)
    if quote.price_basis != "firm":
        return Assessment(quote, before, after, "index-linked",
                          "index-linked: metal is adjusted at shipment")  # fmt: skip
    if after < floor:
        reason = (
            f"firm price; margin falls from {before:.1%} to {after:.1%}, "
            f"below the {floor:.0%} floor (memo 2.1)"
        )
        return Assessment(quote, before, after, "revise", reason)
    return Assessment(quote, before, after, "keep", f"margin stays at {after:.1%}")


def summarize(results: list[Assessment]) -> dict[str, int]:
    counts = {"checked": len(results), "revise": 0, "keep": 0, "index-linked": 0}
    for r in results:
        counts[r.action] += 1
    return counts
