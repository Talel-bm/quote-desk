"""Use case: copper moves; re-check every open quote and draft revisions where needed.

    uv run quote-desk reprice --copper 12      # copper +12%

1. Price each open quote's part with the cost model at today's prices, then with the
   moved copper price (the model's should-cost carries the metal; ADR 6).
2. `workforce.reprice.assess` decides: index-linked (nothing to do), keep, or revise.
3. Each "revise" gets a new draft at the target margin, with the reason and the before /
   after, routed by the authority policy into the inbox like any other draft. Nothing is
   sent: a person approves the revision.
The whole run is recorded in the event log as one run with its steps.
"""

import sqlite3
import time
from dataclasses import asdict
from datetime import date

from quote_desk.core.events import NewEvent
from quote_desk.core.quote import Customer, PricedLine
from quote_desk.forge.serve import Pricer, price_part
from quote_desk.forge.should_cost import known_prices, shock
from quote_desk.foundation import read
from quote_desk.products.families import catalog_config
from quote_desk.services.rfq import Deps, finish, step
from quote_desk.storage.db import transaction
from quote_desk.storage.events import append, read_stream
from quote_desk.workforce.policy import Policy
from quote_desk.workforce.quote import draft
from quote_desk.workforce.reprice import OpenQuote, assess, summarize


def margin_floor(policy: Policy) -> float:
    """The margin floor is the policy's R-LOW-MARGIN threshold: one number, one place."""
    rule = next(r for r in policy.rules if r.id == "R-LOW-MARGIN")
    return float(rule.when[0].value)


def run_number(conn: sqlite3.Connection) -> str:
    n = conn.execute("SELECT COUNT(*) FROM runs WHERE run_id LIKE 'RP-%'").fetchone()[0] + 1
    return f"RP-{n:04d}"


def reprice(conn: sqlite3.Connection, deps: Deps, pricer: Pricer, copper_change: float) -> dict:
    """Re-check all open quotes after copper moves by `copper_change` (0.12 = +12%)."""
    clock, as_of = deps.clock, deps.as_of
    run_id = run_number(conn)
    with transaction(conn):
        append(
            conn,
            [
                NewEvent(
                    stream=f"run:{run_id}",
                    type="run.started",
                    actor="agent:repricing",
                    run_id=run_id,
                    sim_at=clock.now(),
                    payload={"kind": "reprice", "detail": f"copper {copper_change:+.0%}"},
                )
            ],
        )

    t = time.perf_counter()
    latest = str(pricer.plan.prices.index[-1])
    if str(known_prices(pricer.plan, as_of).name) != latest:  # the shock must hit what is read
        raise ValueError(f"should-cost on {as_of} does not read the latest month {latest}")
    shocked = shock(pricer.plan, "copper", copper_change)
    floor = margin_floor(deps.policy)
    customers = read.table("customers").set_index("customer_id")
    results = []
    for q in read.table("open_quotes").itertuples():
        cust = customers.loc[q.customer_id].to_dict() | {"customer_id": q.customer_id}
        before = price_part(pricer, q.part_number, int(q.quantity), cust, as_of)
        after = price_part(pricer, q.part_number, int(q.quantity), cust, as_of, plan=shocked)
        quote = OpenQuote(
            q.quote_id,
            q.customer_id,
            q.part_number,
            int(q.quantity),
            float(q.quoted_unit_price),
            str(q.price_basis),
            before["p50"],
            after["p50"],
        )
        revised = any(
            e.type == "quote.drafted" and e.payload.get("revision")
            for e in read_stream(conn, f"quote:{q.quote_id}")
        )
        results.append((assess(quote, floor, already_revised=revised), after, cust))
    counts = summarize([r for r, _, _ in results])
    detail = (
        f"{counts['checked']} open quotes: {counts['index-linked']} index-linked, "
        f"{counts['keep']} still above the floor, {counts['already below']} already below "
        f"it before the move, {counts['already revised']} already revised, "
        f"{counts['revise']} to revise"
    )
    step(conn, run_id, "reprice", True, detail, t, clock)

    t = time.perf_counter()
    for result, after, cust in results:
        if result.action != "revise":
            continue
        q = result.quote
        item = pricer.items.set_index("part_number").loc[q.part_number]
        family = str(item["product_family"])
        config = catalog_config(family, item.to_dict())
        line = PricedLine(
            family=family,
            quantity=q.quantity,
            config=config,
            unit_cost=round(after["p50"], 2),
            p10=round(after["p10"], 2),
            p90=round(after["p90"], 2),
            catalog_item=q.part_number,
            model_id=pricer.meta["model_id"],
            method=f"reprice: copper {copper_change:+.0%}",
        )
        customer = Customer(
            customer_id=q.customer_id,
            name=cust["name"],
            segment=cust["segment"],
            email_domain=cust["email_domain"],
            contact_email=cust["contact_email"],
        )
        intro = (
            f"Following the recent move in copper prices, we are revising our quotation "
            f"{q.quote_id}. Revised pricing:"
        )
        drafted, decided = draft(
            q.quote_id, customer, [line], [], deps.policy, date.fromisoformat(as_of), intro
        )
        drafted["revision"] = asdict(result.quote) | {
            "margin_before": round(result.margin_before, 4),
            "margin_after": round(result.margin_after, 4),
            "reason": result.reason,
        }
        with transaction(conn):
            append(
                conn,
                [
                    NewEvent(
                        stream=f"quote:{q.quote_id}",
                        type="quote.drafted",
                        actor="agent:repricing",
                        run_id=run_id,
                        sim_at=clock.now(),
                        payload=drafted,
                    ),
                    NewEvent(
                        stream=f"quote:{q.quote_id}",
                        type="policy.decided",
                        actor="agent:repricing",
                        run_id=run_id,
                        sim_at=clock.now(),
                        payload=decided,
                    ),
                ],
            )
    step(conn, run_id, "draft", True, f"{counts['revise']} revision(s) sent to the inbox", t, clock)
    finish(conn, run_id, "inbox", clock)
    return counts | {
        "floor": floor,
        "run_id": run_id,
        "quotes": [
            {
                "quote_id": r.quote.quote_id,
                "action": r.action,
                "reason": r.reason,
                "margin_before": r.margin_before,
                "margin_after": r.margin_after,
            }
            for r, _, _ in results
        ],
    }
