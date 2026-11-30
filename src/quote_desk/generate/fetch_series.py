"""One-time download of the real public series of SPEC 1.4 from FRED (St. Louis Fed).

    uv run quote-desk fetch-series     # needs FRED_API_KEY in .env (a free key)

The result is a small CSV committed to the repo (`data/raw/fred_series.csv`, one row per
month and series), so generating the world never needs the internet or the key. Daily
and weekly series are averaged to months by FRED itself (`frequency=m`, `aggregation_method
=avg`). The key is sent only as a request parameter and never printed: an HTTP error is
re-raised with the series id, never with the URL (which would contain the key).
"""

import httpx
import pandas as pd

from quote_desk import config

API = "https://api.stlouisfed.org/fred/series/observations"
RAW_CSV = config.ROOT / "data" / "raw" / "fred_series.csv"
START, END = "2023-11-01", "2026-10-31"  # the history window (same as the metal prices)

# Series id -> what it drives in the world (SPEC 1.4). Provenance in data/raw/README.md.
SERIES = {
    "A35SNO": "new orders, electrical equipment: RFQ arrival rate",
    "WPU10260314": "PPI copper wire and cable: wire and bus prices",
    "WPU10170710": "PPI cold-rolled steel sheet: sheet steel price",
    "WPU1017": "PPI steel mill products: general steel",
    "PCU335311335311P": "PPI transformers: realism check on price levels",
    "PCU335313335313": "PPI switchgear: realism check and breaker prices",
    "IPG335S": "industrial production, electrical equipment: realism check",
    "CAPUTLG335S": "capacity utilization, electrical equipment: realism check",
    "CES3000000008": "average hourly earnings, manufacturing: labor rate trend",
    "DTCDFSA066MSFRBPHI": "Philadelphia Fed delivery times: supplier slip pressure",
    "DEXCAUS": "Canadian dollars per US dollar: Québec currency",
}


class FetchError(RuntimeError):
    """A download failed; the message names the series, never the URL or the key."""


def parse_observations(series_id: str, payload: dict) -> pd.DataFrame:
    """FRED's JSON observations -> rows (month 'YYYY-MM', series_id, value).

    FRED writes a missing value as "."; those rows are dropped (and the window check
    then says which months are missing).
    """
    rows = [
        {"month": obs["date"][:7], "series_id": series_id, "value": float(obs["value"])}
        for obs in payload.get("observations", [])
        if obs.get("value") not in (None, "", ".")
    ]
    return pd.DataFrame(rows, columns=["month", "series_id", "value"])


def check_window(df: pd.DataFrame, start: str = START, end: str = END) -> pd.DataFrame:
    """Every series must have every month of the window, once."""
    months = pd.period_range(start[:7], end[:7], freq="M").strftime("%Y-%m")
    problems = []
    for sid, g in df.groupby("series_id"):
        missing = sorted(set(months) - set(g["month"]))
        if missing or g["month"].duplicated().any():
            problems.append(f"{sid}: {len(missing)} missing month(s) {missing[:3]}")
    if problems:
        raise ValueError("incomplete series: " + "; ".join(problems))
    return df


def fetch_one(client: httpx.Client, series_id: str, key: str) -> pd.DataFrame:
    params = {
        "series_id": series_id, "api_key": key, "file_type": "json",
        "observation_start": START, "observation_end": END,
        "frequency": "m", "aggregation_method": "avg",
    }  # fmt: skip
    try:
        response = client.get(API, params=params, timeout=60)
        response.raise_for_status()
    except httpx.HTTPError as exc:  # its message would contain the URL with the key
        status = getattr(getattr(exc, "response", None), "status_code", "no response")
        raise FetchError(f"FRED download of {series_id} failed ({status})") from None
    return parse_observations(series_id, response.json())


def fetch(key: str | None = None) -> pd.DataFrame:
    """Download every series for the window, check it, save the CSV."""
    key = key if key is not None else config.settings.fred_api_key.get_secret_value()
    if not key:
        raise FetchError(
            "FRED_API_KEY is empty: get a free key from FRED (St. Louis Fed) and put it in .env"
        )
    with httpx.Client(headers={"User-Agent": "quote-desk"}) as client:
        frames = [fetch_one(client, sid, key) for sid in SERIES]
    df = check_window(pd.concat(frames, ignore_index=True))
    df = df.sort_values(["series_id", "month"], ignore_index=True)
    RAW_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(RAW_CSV, index=False, lineterminator="\n")
    print(f"Wrote {len(df)} rows ({df['series_id'].nunique()} series) to {RAW_CSV.name}")
    return df
