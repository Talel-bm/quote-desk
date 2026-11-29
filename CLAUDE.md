# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project status

**`SPEC.md` v3 is the source of truth** (the owner sometimes calls it "v2"); each built step has a dated **status block** in SPEC.md with decisions, measured numbers, audit table and known limits: read the relevant one before touching that area. Design: `docs/architecture.md` and ADRs 0001-0016 in `docs/adr/`.

Done (all merged to `main`, deployed at https://tbm99-quote-desk.hf.space): Steps 0-2 (scaffold, generate, foundation v1), **3** (engineering base, event log, thin end-to-end app), **4a** (acquired Québec plant as an Excel source, onboarded and scored), **6a** (cost model: should-cost + LightGBM ratio quantiles + conformal ranges, pre-registered backtest), **7a** (Claude Haiku 5.5 reads RFQs; held-out eval), **8a** (copper repricing, policy page + simulation, evidence page), **8b-lite** (follow-up agent on a simulated business clock). The interview (2026-12-02) cut is done; **the owner's goal now is to finish the whole spec**, not to stop.

**Next: Step 4b** (plan shown to the owner, awaiting go): suppliers (~12, hidden on-time rate / slip size / price spread, 2-3 per purchased component), purchase orders per won job (order, promised, received; slips, only some announced as a date change = silent slips), weekly capacity per work center (winding, core, assembly, test, paint/fab: hour buckets, FIFO by win date, a job starts when its parts arrived, load > 100% -> overtime then backlog) so ship dates and shop load come OUT of the queue; new ERP tables `suppliers`, `purchase_orders` (history + open), `work_centers`, promised date on jobs, a little planted mess; truth file (true arrivals, slip causes, queue waits; evals only); extend the North contract; re-run forge-train and the pre-registered backtest (numbers will move: re-measure honestly) and `world check`-style bands (supplier on-time 80-95%, lead-time order by family, backlog features beat a family median for lead time). Open decision: weekly hour buckets (recommended) vs SimPy (new dependency). After 4b: 4c three new families -> 4d real series + full error ledger + world check -> 4e day-by-day engine with causes and `world advance` -> Step 5 Foundation v2 -> 6b+ (lead time, win model, cold start) -> 7b+ -> 8c+ (event-bus agents, supply impact, 10-day replay) -> 9 remaining pages -> 10 sealed world.

Private, git-ignored: `SPEC.private.md`, `research.private/` (research reports, `00_mapping.md`, `INTERVIEW_PREP.md`).

Space: paid cpu-upgrade, sleeps after 1 h. Deploy = `uv run python -m quote_desk.deploy.space --stage <scratch dir>` then `uvx --from huggingface_hub hf upload TBM99/quote-desk <dir> . --repo-type space` (stop any local `quote-desk serve` first: it locks the .exe). The Space needs the owner to add an `ANTHROPIC_API_KEY` secret (not yet done when last checked: provider showed `fake`); never upload the key yourself. Locally `.env` has the key and `LLM_PROVIDER=claude`.

## How each step is run (owner-approved; adapted from the owner's CoverageCheck project)

1. Read SPEC.md's section for the step. Survey the REAL data first with small scratch scripts, so the plan rests on evidence.
2. Show a short plan with the decisions that need the owner (recommend one option); wait for approval.
3. Code in small pure functions with docstrings that say why. Review outputs on real data by hand.
4. Tests: unit tests per rule; real-data tests; hand-checked cases as EXACT sets; a "never again" test for every bug found; then a mutation check (break each rule in memory via a scratch script, restore in `finally`, confirm some test fails; add a test for any survivor).
5. **One** independent audit agent per step: read-only, scratch outside the repo, briefed with the owner's decisions so it does not re-argue them. Verify every audit claim on real data before acting; show the owner a fix / record-for-later / reject table.
6. Update the step's status in SPEC.md (decisions, measured numbers, known limits), explain each new function in plain language, commit.

Evidence rules (ADR 0016): pass criteria go in `evals/preregistration.yaml` BEFORE a measured run and are applied as written; tune on dev sets only; the sealed world and intake held-out set are opened once after the freeze tag; every reported number is a `Metric` with CI, n and a Measured / Derived / Projected label; UI and README numbers come only from generated files with freshness tests. UI pages: show ASCII options first; the owner looks at each page before commit.

Private, git-ignored: `SPEC.private.md` (original v1 spec), `research.private/` (seven research reports + `00_mapping.md`). Never commit or quote them in tracked files.

## Architecture notes

- `src/quote_desk/config.py` is the single source of paths, `SEED`, and LLM settings (`LLM_PROVIDER`, Gemini/Ollama model names, read from `.env`; see `.env.example`). Don't rebuild paths or read env vars elsewhere.
- Two SQLite databases in `DATA_DIR` (`data/generated/`, overridable with `QUOTEDESK_DATA_DIR`): `erp.sqlite` is the synthetic ERP, rebuilt by `generate/` and treated as read-only after Foundation; `app.sqlite` holds app state (approval inbox, feedback, quotes) so regenerating the ERP never wipes it.
- Tests use the `tmp_data_dir` fixture in `tests/conftest.py` to redirect `DATA_DIR` to a temp folder.
- CLI subcommands live in `src/quote_desk/__init__.py` (argparse, lazy imports per command). Add new steps there (e.g. `clean`, `train`).

### Generate (`generate/`)
- Metal prices: copper/aluminum are **real** World Bank Pink Sheet data in the committed `data/raw/commodity_prices_worldbank.csv` (refresh with `quote-desk fetch-commodities`; provenance in `data/raw/README.md`). Electrical steel is **synthetic**, derived from real iron ore. History window is 2023-11 to 2026-10. Use `commodity.prices_on()` for any price lookup.
- `cost_model.py` holds the hidden "true cost" rules: planned cost (materials ∝ kVA^0.75, learning curve, wage inflation) plus hidden drivers the ERP never records (supplier spread, per-customer extra work, monthly shop load, noisier rare options, rework, rare major overruns). It is generator-only: never write its formulas into the ERP or import it from `forge/`, since the model must learn cost from job history.
- `synth_erp.build_erp(seed, n_jobs, messy=True)` builds clean tables, then `add_mess()` applies the deliberate mess (legacy duplicate part numbers, `quote`/`cancelled` rows in `jobs`, kg/lb mix in `boms`, ×10 unit-cost typos, ~3% blanks) using a separate RNG, so `messy=False` gives the identical clean data underneath.
- Generator eval `quote-desk check-generator`: out-of-the-box LightGBM on clean won jobs should land at ~10-20% MAPE (currently ~10-13% across seeds), with a formula oracle (exact plan, no hidden factors) as reference. Re-run it after any change to `cost_model.py` or job generation.
- Copper rises ~77% over the window, mostly in year 3, but the measured year-3 penalty for LightGBM is small (<1 MAPE point); still worth a material-cost-at-quote-date feature in Forge.

### Foundation (`foundation/`)
- **Generic engine + per-source contract.** `clean.py`, `profile.py`, `load.py`, `quality_report.py` contain no domain knowledge; all business meaning lives in `foundation/contracts/<source>.py` (keys, foreign keys, types, units, identity columns for duplicate merging, dataset filters, outlier comparison groups). A new source needs a new contract, not engine changes. `field_service_demo.py` + `data/samples/field_service/` prove this.
- **Must not exploit generator internals** (e.g. the `L4xxxx` prefix or exact ×10 factors). Contracts state only what a customer could say. The clean `messy=False` tables are used only in `tests/test_foundation_eval.py` to score cleaning (all typos caught, real overruns not sent to review).
- Agreed policies: outliers are **flagged, not removed** (`is_outlier`, `outlier_z`, `outlier_group`); only extreme cases (≥5× typical) and orphan references go to `review_queue`; everything else is automatic and logged in `audit`; excluded rows go to `quarantine` with a reason and the raw row; **missing values are left for Forge**; output is identical on rerun.
- Outputs in `data/generated/foundation.sqlite`: cleaned tables (same names), `cost_history` (what Forge trains on: won jobs + config + customer + outlier flags), `crosswalk`, `audit`, `quarantine`, `review_queue`. Forge should read from here, not from `erp.sqlite`, and map part numbers via the cleaned tables.
- Report (`quality_report.md`): plain-language summary + safeguards table first, technical detail after.
- New data flow (`foundation/cli.py`): profile → `draft_contract.py` guesses keys, types (tolerating ~5% bad values), and links (≥70% of values found), leaving TODOs for business rules → `load_contract_file()` executes a contract `.py` file (only load reviewed files). Outputs go to `data/generated/<source name>/`. On the ERP the draft recovers all hand-written keys and links.

## Practical lessons from building Steps 3-8b (keep doing these)

- **Escaping trap (Windows Git Bash):** inline `python - <<'PY'` / heredocs here turn `\n` inside Python strings into real newlines and sometimes fail to parse. For edits containing `\n`, regexes or apostrophes, use the Edit tool, or write a script file with the Write tool and run it. Never write a literal `\n` into a Dockerfile (it broke the Space build once; `tests/test_deploy.py` guards it).
- **Pipes hide failures:** `pytest ... | tail -1 && git commit` commits even when tests fail. Read the test line before committing.
- **One audit agent per step** (owner rule), with a tight brief: scope files, the owner's decisions not to re-argue, a tool-call budget, "verify every claim, ranked list with file:line". Reproduce each finding before fixing; add a never-again test; record fixed / recorded / accepted in the step's SPEC status block. Audits found real bugs every step.
- After each generator change: `quote-desk generate && clean && forge-train` (and `onboard-quebec`), then re-check that the pre-registered pass rules still hold.
- Every UI number comes from an API or a generated file; never type numbers into TSX. README numbers must match `/api/model` / `evals/results` (check before committing).
- Stop any local `quote-desk serve` before `uv` commands that rebuild the package (Windows locks `quote-desk.exe`).

## Git workflow

Repo is public (github.com/Talel-bm/quote-desk). One branch per SPEC step (`step-N-<name>`), small commits, then `git merge --no-ff` into `main` and push. Never squash-merge (keeps daily commits on the contribution graph) and never force-push. `SPEC.private.md` is git-ignored; don't name the target company in tracked files.

## Tooling

Python 3.12, managed with **uv** (`uv_build` backend, `src/` layout, lockfile in `uv.lock`).

```sh
uv sync                      # install deps + dev group (pytest, ruff)
uv run quote-desk generate   # build data/generated/erp.sqlite (--seed, --jobs)
uv run quote-desk check-generator     # eval: LightGBM MAPE on the clean synthetic data
uv run quote-desk clean               # Foundation: foundation.sqlite + quality_report.md
uv run quote-desk clean --demo        # same engine on the unrelated field-service sample
uv run quote-desk profile --source PATH          # any new data: CSV folder, .csv or SQLite
uv run quote-desk draft-contract --source PATH   # guessed contract (keys/types/links) to review
uv run quote-desk clean --source PATH [--contract FILE]  # no --contract = auto draft + clean
uv run quote-desk forge-train      # backtest + train + save the champion cost model (models/)
uv run quote-desk forge-backtest   # the pre-registered backtest as JSON
uv run quote-desk forge-oracle     # evals: model vs the generator's oracles
uv run quote-desk reprice --copper 12   # re-check open quotes after a copper move
uv run quote-desk onboard-quebec   # evals: generate the acquired plant's Excel export, onboard it, score it
uv run quote-desk eval-intake      # evals: rules vs Claude Haiku on generated RFQs (dev + frozen held-out); writes evals/results/intake_eval.json (committed). Costs ~1 cent: live API calls
uv run quote-desk serve            # API + web app (HOST/PORT); build web/ first: cd web && npm run build
uv run quote-desk fetch-commodities   # one-time refresh of real metal prices (needs internet)
uv run pytest                # run all tests
uv run pytest path/to/test_file.py::test_name   # run a single test
uv run ruff check .          # lint
uv run ruff format .         # format
uv add <pkg> / uv add --dev <pkg>   # add dependencies (keeps uv.lock in sync)
```

## Environment & data

- Secrets/config come from a `.env` file at the repo root (git-ignored; `python-dotenv` is a dependency). Don't commit it.
- `data/generated/` is git-ignored — treat it as an output location for generated data, not source.

## Declared stack

Dependencies in `pyproject.toml` indicate the intended building blocks (full target list in SPEC.md section 8; new ones are approved by the owner and added with `uv add` when a step needs them):
- API/UI: FastAPI + uvicorn (native SSE) serving a React app in `web/` (Vite, TypeScript, Tailwind, shadcn/ui, Recharts). Streamlit is being removed (ADR 0010).
- LLM clients: `google-genai` (Gemini) and `ollama` (local models)
- ML: LightGBM, scikit-learn, SHAP (explainability), pandas/numpy
- Inputs/fixtures: `pypdf` (PDF parsing), `faker` (synthetic data), `httpx`

## Goal and Rules
- "I'm building a portfolio demo I must be able to explain line by line.
Work in small steps. Before writing code, show a short plan. After
writing code, explain what each new function does in plain language."
- "Python 3.12 via uv. Add dependencies only with `uv add`, and ask first."
- "Keep it simple: no frameworks beyond the stack in SPEC.md. No LangChain."
- "Every LLM output is validated with Pydantic and retried on failure."
- "All data is synthetic. Never use real company names except in the README's
         closing context section."
- "Write a pytest test for each module."
- "Commit after each finished step with a clear message."