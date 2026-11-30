# Raw data

## commodity_prices_worldbank.csv

Real monthly average prices, November 2023 to October 2026, in nominal US dollars.

- `copper_usd_per_mt`, `aluminum_usd_per_mt`: US$ per metric ton.
- `iron_ore_usd_per_dmtu`: iron ore, CFR spot, US$ per dry metric ton unit. Used only to steer the synthetic electrical-steel series (the Pink Sheet has no electrical-steel price).

Source: World Bank, *Commodity Price Data (The Pink Sheet)*, "CMO Historical Data Monthly", sheet "Monthly Prices", edition updated November 3, 2026. https://www.worldbank.org/commodities

Regenerate with `uv run quote-desk fetch-commodities`.

## fred_series.csv

Real monthly values, November 2023 to October 2026, one row per (month, series_id).
Daily and weekly series are monthly averages computed by FRED (`frequency=m`,
`aggregation_method=avg`). What each series drives is listed in
`src/quote_desk/generate/fetch_series.py` (SPEC 1.4): A35SNO, WPU10260314, WPU10170710,
WPU1017, PCU335311335311P, PCU335313335313, IPG335S, CAPUTLG335S, CES3000000008,
DTCDFSA066MSFRBPHI, DEXCAUS.

Source: FRED, Federal Reserve Bank of St. Louis, https://fred.stlouisfed.org (API
`fred/series/observations`), downloaded 2026-11-30. Regenerate with
`uv run quote-desk fetch-series` (needs a free `FRED_API_KEY` in `.env`).
