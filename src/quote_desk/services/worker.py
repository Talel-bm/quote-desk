"""The background worker: claims queued jobs one at a time and runs them.

One worker, by design (ADR 5): SQLite has one writer, and a single worker keeps the
order of events easy to reason about. The API starts it in a thread at startup.
"""

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from quote_desk import config
from quote_desk.core.clock import SimClock, SystemClock
from quote_desk.core.quote import PricedLine
from quote_desk.forge import registry
from quote_desk.forge.serve import Pricer, price_with_model
from quote_desk.foundation import read
from quote_desk.intake.claude import ClaudeLLM, GatedLLM
from quote_desk.intake.llm import FakeLLM, LLMClient
from quote_desk.services.rfq import Deps, finish, process_rfq
from quote_desk.storage import jobs
from quote_desk.storage.db import connect, transaction
from quote_desk.workforce.policy import Policy, load_policy

POLICY_FILE = config.ROOT / "policy" / "authority.yaml"


def make_llm(provider: str) -> LLMClient:
    """The configured reading model. Claude needs a key; without one, the rules model."""
    key = config.ANTHROPIC_API_KEY.get_secret_value()
    if provider == "claude" and key:
        return GatedLLM(ClaudeLLM(key, config.ANTHROPIC_MODEL), config.LLM_DAILY_LIMIT)
    return FakeLLM()


def load_default_policy(path: Path = POLICY_FILE) -> Policy:
    return load_policy(path.read_text(encoding="utf-8"))


def shipped_before(history, as_of: str):  # type: ignore[no-untyped-def]
    """Only jobs whose actual cost was known on the business date (audit B2)."""
    import pandas as pd

    return history[pd.to_datetime(history["ship_date"]) < pd.Timestamp(as_of)]


def load_pricer() -> Pricer | None:
    """The champion cost model with the data it needs, or None if none is trained."""
    champion = registry.load_champion()
    if champion is None:
        return None
    model, meta, metrics = champion
    items = read.table("items")
    return Pricer(
        model=model,
        meta=meta,
        metrics=metrics,
        plan=registry.load_planning(),
        items=items[items["item_type"] == "finished"],
        history=shipped_before(read.cost_history(), config.AS_OF),
        metal_prices=read.metal_prices(),
    )


def model_pricing(pricer: Pricer | None) -> Callable[..., PricedLine] | None:
    """The pricing function for Deps: the trained model, or None for the baseline."""
    if pricer is None:
        return None
    return lambda line, customer, as_of: price_with_model(line, pricer, customer, as_of)


def default_deps() -> Deps:
    """Real dependencies: the configured model, the policy file, Foundation's data."""
    return Deps(
        llm=make_llm(config.LLM_PROVIDER),
        policy=load_default_policy(),
        history=read.cost_history(),
        prices=read.metal_prices(),
        find_customer=read.customer_by_domain,
        clock=SimClock(SystemClock()),  # the business date; the API loads its offset
        price=model_pricing(load_pricer()),
    )


def run_once(conn: sqlite3.Connection, deps: Deps) -> bool:
    """Claim and run one job; return False if the queue was empty."""
    with transaction(conn):
        job = jobs.claim(conn)
    if job is None:
        return False
    try:
        if job["kind"] == "rfq":
            process_rfq(conn, job["payload"]["run_id"], deps)
        with transaction(conn):
            jobs.complete(conn, job["id"])
    except Exception as exc:  # recorded and retried; never kills the worker
        with transaction(conn):
            gave_up = jobs.fail(conn, job["id"], f"{type(exc).__name__}: {exc}"[:500])
        if gave_up and job["kind"] == "rfq":  # the run must end, not stay "running"
            finish(conn, job["payload"]["run_id"], "failed", deps.clock)
    return True


def run_forever(
    db_path: Path, deps: Deps, stop: threading.Event, idle_seconds: float = 0.2
) -> None:
    """Work until `stop` is set; sleep briefly when there is nothing to do."""
    conn = connect(db_path)
    while not stop.is_set():
        if not run_once(conn, deps):
            stop.wait(idle_seconds)
    conn.close()
