"""The one-time FRED download: parsing, the window check, and never leaking the key."""

import httpx
import pandas as pd
import pytest

from quote_desk.generate import fetch_series as fs

SECRET = "abc123secretkey"


def payload(months, value="1.5"):
    return {"observations": [{"date": f"{m}-01", "value": value} for m in months]}


def window_months():
    return list(pd.period_range("2023-11", "2026-10", freq="M").strftime("%Y-%m"))


def test_parse_drops_fred_missing_values():
    df = fs.parse_observations(
        "X",
        {
            "observations": [
                {"date": "2024-01-01", "value": "2.5"},
                {"date": "2024-02-01", "value": "."},
            ]
        },  # fmt: skip
    )
    assert df.to_dict("records") == [{"month": "2024-01", "series_id": "X", "value": 2.5}]


def test_window_check_names_the_incomplete_series():
    full = fs.parse_observations("A", payload(window_months()))
    short = fs.parse_observations("B", payload(window_months()[:-2]))
    fs.check_window(full)
    with pytest.raises(ValueError, match="B: 2 missing"):
        fs.check_window(pd.concat([full, short]))


def test_an_empty_key_stops_before_any_request(monkeypatch):
    with pytest.raises(fs.FetchError, match="FRED_API_KEY is empty"):
        fs.fetch(key="")


def test_a_failed_download_never_shows_the_key():
    """httpx error messages contain the URL, and the URL would contain the key."""

    def server(request: httpx.Request) -> httpx.Response:
        assert request.url.params["api_key"] == SECRET  # sent as a parameter only
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        with pytest.raises(fs.FetchError) as info:
            fs.fetch_one(client, "A35SNO", SECRET)
    assert SECRET not in str(info.value) and "A35SNO" in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_fetch_one_asks_for_monthly_averages_of_the_window():
    seen = {}

    def server(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        return httpx.Response(200, json=payload(["2024-01"]), request=request)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        df = fs.fetch_one(client, "DEXCAUS", SECRET)
    assert seen["frequency"] == "m" and seen["aggregation_method"] == "avg"
    assert (seen["observation_start"], seen["observation_end"]) == (fs.START, fs.END)
    assert df["value"].tolist() == [1.5]
