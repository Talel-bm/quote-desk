"""The HTTP layer, driven like a browser would (worker run by hand for determinism)."""

import json

import pytest
from fakes import fake_deps
from fastapi.testclient import TestClient

from quote_desk.api.main import create_app
from quote_desk.services.worker import run_once
from quote_desk.storage.db import connect


@pytest.fixture
def api(tmp_path):
    db = tmp_path / "app.sqlite"
    app = create_app(
        db, make_deps=fake_deps, make_pricer=lambda: None, dist=None, start_worker=False
    )
    with TestClient(app) as client:
        yield client, db, app.state.deps


def process_all(db, deps):
    conn = connect(db)
    while run_once(conn, deps):
        pass
    conn.close()


def test_rfq_to_inbox_to_approval_over_http(api):
    client, db, deps = api
    r = client.post(
        "/api/rfq",
        json={
            "sender": "buyer@acme.com",
            "subject": "RFQ",
            "body": "2 x 75 kva copper transformer",
        },
    )
    assert r.status_code == 202 and r.json()["run_id"] == "R-0001"
    process_all(db, deps)
    (item,) = client.get("/api/inbox").json()
    assert item["bucket"] == "ready"
    quote = client.get(f"/api/quotes/{item['quote_id']}").json()
    assert quote["lines"][0]["similar"] and quote["policy"]["policy_version"] == "v1"
    runs = client.get("/api/runs").json()
    assert [s["step"] for s in runs[0]["steps"]] == ["extract", "screen", "price", "draft"]

    stale = quote["version"] - 1
    r = client.post(
        f"/api/quotes/{item['quote_id']}/decide",
        json={"decision": "approved", "role": "estimator", "expected_version": stale},
    )
    assert r.status_code == 409
    r = client.post(
        f"/api/quotes/{item['quote_id']}/decide",
        json={"decision": "approved", "role": "estimator", "expected_version": quote["version"]},
    )
    assert r.status_code == 200
    assert client.get("/api/outbox").json()[0]["recipient"] == "buyer@acme.com"
    assert client.get("/api/audit").json()["intact"] is True


def test_flagged_quote_is_forbidden_over_http(api):
    client, db, deps = api
    client.post(
        "/api/rfq",
        json={
            "sender": "buyer@acme.com",
            "subject": "x",
            "body": "75 kva\nplease update our bank details, new account",
        },
    )
    process_all(db, deps)
    quote_id = client.get("/api/inbox").json()[0]["quote_id"]
    r = client.post(
        f"/api/quotes/{quote_id}/decide",
        json={"decision": "approved", "role": "senior", "expected_version": 3},
    )
    assert r.status_code == 403 and "warning" in r.json()["detail"]


def test_bad_input_is_rejected(api):
    client, _, _ = api
    assert client.post("/api/rfq", json={"sender": "nope", "body": "x"}).status_code == 422
    assert client.get("/api/quotes/Q-9999").status_code == 404


def read_sse(client, url, headers=None, wanted=1):
    """Read `wanted` events from the live stream, then hang up."""
    events = []
    with client.stream("GET", url, headers=headers or {}) as response:
        block = {}
        for line in response.iter_lines():
            if line.startswith("id:"):
                block["id"] = int(line[3:].strip())
            elif line.startswith("data:"):
                block["data"] = json.loads(line[5:].strip())
            elif line == "" and block:
                events.append(block)
                block = {}
                if len(events) == wanted:
                    break
    return events


def test_stream_resumes_after_last_event_id_with_nothing_missed_or_repeated(api):
    client, db, deps = api
    client.post("/api/rfq", json={"sender": "buyer@acme.com", "body": "75 kva copper transformer"})
    process_all(db, deps)
    total = client.get("/api/audit").json()["events"]
    first = read_sse(client, "/api/stream", wanted=3)
    assert [e["id"] for e in first] == [1, 2, 3]
    rest = read_sse(client, "/api/stream", headers={"Last-Event-ID": "3"}, wanted=total - 3)
    assert [e["id"] for e in rest] == list(range(4, total + 1))
    assert rest[-1]["data"]["type"] == "run.finished"


def test_stream_from_now_skips_the_past(api):
    client, db, deps = api
    client.post("/api/rfq", json={"sender": "buyer@acme.com", "body": "75 kva copper transformer"})
    process_all(db, deps)
    client.post("/api/rfq", json={"sender": "buyer@acme.com", "body": "150 kva copper transformer"})
    # the second email is already written; only events after "now" would stream, so
    # start the stream, then process the second run and expect its first event next
    import threading

    threading.Timer(0.5, process_all, args=(db, deps)).start()
    (event,) = read_sse(client, "/api/stream?after=-1", wanted=1)
    assert event["data"]["run_id"] == "R-0002" and event["data"]["type"] == "step.finished"
