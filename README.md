# QuoteDesk

An AI quote desk for a fictional two-plant electrical-equipment group (Lakeshore Group).
A request for quote arrives by email; the system reads it, prices it from past jobs,
drafts the quote and reply, and holds everything for a human "yes" under a cited
authority policy. Every action is recorded in a tamper-evident event log.

All company data is synthetic. Metal prices are real (World Bank Pink Sheet).

**Status:** work in progress, built in public. The walking skeleton (every layer in its
thinnest form, end to end) is running; the full plan is in [SPEC.md](SPEC.md) and the
design in [docs/architecture.md](docs/architecture.md) with decision records in
[docs/adr/](docs/adr/).

```sh
uv sync
uv run quote-desk generate      # the synthetic ERP
uv run quote-desk clean         # Foundation: cleaned data + quality report
cd web && npm ci && npm run build && cd ..
uv run quote-desk serve         # http://127.0.0.1:8000
```

The default model is a scripted fake (no key needed); see `.env.example`.
