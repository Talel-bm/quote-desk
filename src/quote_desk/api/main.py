"""The HTTP layer: JSON endpoints, a live event stream, and the built React app.

    uv run quote-desk serve          # http://127.0.0.1:8000  (HOST / PORT to change)

    POST /api/rfq                    an email in -> 202 {run_id}; processed in the background
    GET  /api/inbox                  drafted quotes and their bucket
    GET  /api/quotes/{id}            everything the quote page shows, and its version
    POST /api/quotes/{id}/decide     approve / reject (403 if the policy forbids, 409 if stale)
    GET  /api/runs                   recent runs with their steps
    GET  /api/outbox                 approved replies waiting to be sent
    GET  /api/stream                 server-sent events: every new event in the log, live
    GET  /api/audit                  verify the hash chain

One process, one port: uvicorn serves the API and `web/dist`, and runs the background
worker in a thread (ADR 5, ADR 10). The routes only call `services`; no logic lives here.
"""

import asyncio
import json
import os
import re
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from quote_desk import config
from quote_desk.core.clock import SimClock
from quote_desk.forge import registry
from quote_desk.forge.serve import Pricer
from quote_desk.services import inbox
from quote_desk.services.policy_sim import simulate
from quote_desk.services.reprice import reprice
from quote_desk.services.rfq import Deps, submit_rfq
from quote_desk.services.timeline import advance, decide_followup, followup_summary, load_offset
from quote_desk.services.worker import default_deps, load_pricer, run_forever
from quote_desk.storage.db import connect
from quote_desk.storage.events import ConcurrencyError, read_after, verify_chain

POLL_SECONDS = 0.3  # how often the live stream checks the log for new events
DIST = config.ROOT / "web" / "dist"


class RFQIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sender: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    subject: str = Field(default="", max_length=200)
    body: str = Field(min_length=3, max_length=20_000)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    role: Literal["estimator", "senior"]  # who is acting (no login in the demo)
    reason: str = Field(default="", max_length=500)
    expected_version: int  # the version on screen: a stale screen cannot decide


class RepriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    copper_pct: float = Field(ge=-50, le=100)  # e.g. 12 for copper +12%


class AdvanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(ge=1, le=60)


class FollowupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    role: Literal["estimator", "senior"]


class SimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: str
    value: float


class SpaFiles(StaticFiles):
    """The built React app; an unknown non-API path gets index.html, so the app's own
    routes survive a page reload (same as CoverageCheck)."""

    async def get_response(self, path: str, scope: Scope):  # noqa: ANN201
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as missing:
            if missing.status_code != 404 or path.startswith("api"):
                raise
            return await super().get_response("index.html", scope)


def create_app(
    db_path: Path,
    make_deps: Callable[[], Deps] = default_deps,
    make_pricer: Callable[[], Pricer | None] = load_pricer,
    dist: Path | None = DIST,
    start_worker: bool = True,
) -> FastAPI:
    """Build the app. Tests pass a temporary database, fake deps and no worker thread."""
    deps = make_deps()
    pricer = make_pricer()
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        conn = connect(db_path)  # create and migrate before anything else
        if isinstance(deps.clock, SimClock):
            deps.clock.offset_days = load_offset(conn)  # the business date survives restarts
        conn.close()
        worker = threading.Thread(target=run_forever, args=(db_path, deps, stop), daemon=True)
        if start_worker:
            worker.start()
        yield
        stop.set()

    app = FastAPI(title="QuoteDesk", lifespan=lifespan)
    app.state.deps = deps

    def db() -> Iterator:  # one connection per request
        conn = connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    @app.get("/api/info")
    def info() -> dict:
        domains = deps.history.get("email_domain")
        domain = str(domains.dropna().iloc[0]) if domains is not None else "acme.com"
        return {
            "provider": deps.llm.name,
            "policy_version": deps.policy.version,
            "sample_sender": f"buyer@{domain}",  # a customer on file, for the demo's samples
        }

    @app.get("/api/clock")
    def get_clock(conn=Depends(db)) -> dict:  # noqa: B008
        return {"business_date": deps.clock.now().date().isoformat(),
                "followups": followup_summary(conn)}  # fmt: skip

    @app.post("/api/clock/advance")
    def post_advance(body: AdvanceIn, conn=Depends(db)) -> dict:  # noqa: B008
        """Days pass: the follow-up agent drafts follow-ups and expires old quotes."""
        if not isinstance(deps.clock, SimClock):
            raise HTTPException(409, "this server runs on real time")
        return advance(conn, deps.clock, body.days)

    @app.post("/api/quotes/{quote_id}/followup")
    def post_followup(quote_id: str, body: FollowupIn, conn=Depends(db)) -> dict:  # noqa: B008
        try:
            position = decide_followup(
                conn, quote_id, body.decision, body.role, deps.policy, deps.clock
            )
        except inbox.NotAllowed as exc:
            raise HTTPException(403, str(exc)) from exc
        return {"position": position}

    @app.post("/api/reprice")
    def post_reprice(body: RepriceIn, conn=Depends(db)) -> dict:  # noqa: B008
        """Copper moves: re-check every open quote; revisions go to the inbox."""
        if pricer is None:
            raise HTTPException(503, "no cost model trained: run quote-desk forge-train")
        return reprice(conn, deps, pricer, body.copper_pct / 100)

    @app.get("/api/policy")
    def get_policy() -> dict:
        """The authority policy's rules, each with its memo section's text."""
        memo = (config.ROOT / deps.policy.source_doc).read_text(encoding="utf-8")
        # "2.1 Quoted margin ..." plus its indented continuation lines
        sections = dict(re.findall(r"^(\d+\.\d+) (.+(?:\n    .+)*)", memo, re.M))
        return {
            "version": deps.policy.version,
            "rules": [
                r.model_dump() | {"memo": " ".join(sections.get(r.source, "").split())}
                for r in deps.policy.rules
            ],
        }

    @app.post("/api/policy/simulate")
    def post_simulate(body: SimulateIn, conn=Depends(db)) -> dict:  # noqa: B008
        try:
            return simulate(conn, deps.policy, body.rule_id, body.value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/sources")
    def get_sources() -> dict:
        """How onboarding the acquired Québec plant's workbook went (evals/onboarding.py)."""
        path = config.DATA_DIR / "quebec" / "onboarding.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    @app.get("/api/intake-eval")
    def get_intake_eval() -> dict:
        """Reading models compared on generated emails (evals/results/intake_eval.json)."""
        path = config.ROOT / "evals" / "results" / "intake_eval.json"
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        for split in ("dev", "heldout"):  # per-email detail stays in the file
            for arm in data.get(split, []):
                arm.pop("per_case", None)
        return data

    @app.get("/api/model")
    def get_model() -> dict:
        """The champion cost model's identity and its backtest evidence (Measured, dev world)."""
        champion = registry.load_champion()
        if champion is None:
            return {"model_id": None}
        _, meta, metrics = champion
        keys = ("n_test", "wape", "vs_estimators", "vs_best_baseline", "best_other_baseline",
                "coverage", "median_relative_width", "per_family", "verdict")  # fmt: skip
        return {"model_id": meta["model_id"], "facts": meta["facts"]} | {
            k: metrics[k] for k in keys
        }

    @app.post("/api/rfq", status_code=202)
    def post_rfq(rfq: RFQIn, conn=Depends(db)) -> dict:  # noqa: B008
        return {"run_id": submit_rfq(conn, rfq.sender, rfq.subject, rfq.body, deps.clock)}

    @app.get("/api/inbox")
    def get_inbox(conn=Depends(db)) -> list[dict]:  # noqa: B008
        return inbox.inbox(conn)

    @app.get("/api/quotes/{quote_id}")
    def get_quote(quote_id: str, conn=Depends(db)) -> dict:  # noqa: B008
        row = conn.execute("SELECT data FROM quote_view WHERE quote_id = ?", (quote_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"no quote {quote_id}")
        return json.loads(row["data"]) | {"version": inbox.version(conn, quote_id)}

    @app.post("/api/quotes/{quote_id}/decide")
    def decide(quote_id: str, body: DecisionIn, conn=Depends(db)) -> dict:  # noqa: B008
        try:
            position = inbox.decide_quote(
                conn,
                quote_id,
                body.decision,
                body.role,
                deps.policy,
                deps.clock,
                expected_version=body.expected_version,
                reason=body.reason,
            )
        except inbox.NotAllowed as exc:
            raise HTTPException(403, str(exc)) from exc
        except inbox.AlreadyDecided as exc:
            raise HTTPException(409, str(exc)) from exc
        except ConcurrencyError as exc:
            raise HTTPException(409, "this quote changed since you opened it; reload") from exc
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"position": position}

    @app.get("/api/runs")
    def get_runs(conn=Depends(db)) -> list[dict]:  # noqa: B008
        runs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC, run_id DESC LIMIT 50"
            )
        ]
        for run in runs:
            run["steps"] = [
                dict(s)
                for s in conn.execute(
                    "SELECT step, ok, detail, seconds FROM run_steps WHERE run_id = ?"
                    " ORDER BY position",
                    (run["run_id"],),
                )
            ]
        return runs

    @app.get("/api/outbox")
    def get_outbox(conn=Depends(db)) -> list[dict]:  # noqa: B008
        return inbox.outbox(conn)

    @app.get("/api/audit")
    def audit(conn=Depends(db)) -> dict:  # noqa: B008
        bad = verify_chain(conn)
        count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        return {"events": count, "intact": bad is None, "first_bad_position": bad}

    @app.get("/api/stream", response_class=EventSourceResponse)
    async def stream(
        after: int = 0, last_event_id: str | None = Header(default=None)
    ) -> AsyncIterator[ServerSentEvent]:
        """Every event after `after` (-1: from now on; or the browser's Last-Event-ID on
        reconnect), then
        new ones as they are written. The database is the truth: a reconnecting client
        resumes exactly where it stopped, with nothing missed or repeated."""
        position = int(last_event_id) if last_event_id and last_event_id.isdigit() else after
        conn = connect(db_path)
        if position < 0:  # after=-1: only events written from now on
            position = conn.execute("SELECT COALESCE(MAX(position), 0) FROM events").fetchone()[0]
        try:
            while True:
                for event in read_after(conn, position):
                    position = event.position
                    yield ServerSentEvent(
                        id=str(event.position),
                        event="log",
                        data=event.model_dump(
                            mode="json",
                            include={
                                "position",
                                "stream",
                                "type",
                                "actor",
                                "run_id",
                                "sim_at",
                                "payload",
                            },
                        ),
                    )
                await asyncio.sleep(POLL_SECONDS)
        finally:
            conn.close()

    if dist and dist.is_dir():
        app.mount("/", SpaFiles(directory=dist, html=True), name="web")
    return app


def main() -> None:
    import uvicorn

    app = create_app(config.APP_DB)
    uvicorn.run(
        app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8000))
    )
