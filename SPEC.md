# QuoteDesk: specification (v3)

An AI quote desk for a fictional two-plant electrical-equipment group. Requests for
quote (RFQs) arrive by email and EDI. The system reads them, prices them with an honest
cost range, a delivery promise and a win curve, drafts the quote and reply, and holds
everything for a human "yes". Named agents then keep working over simulated days:
follow-ups, repricing when metal moves, and supplier-delay impact. Every action is
recorded in a tamper-evident log.

All company data is synthetic, produced by a day-by-day world simulator that keeps a
sealed answer key. Metal prices, producer price indexes, wages, exchange rates and order
indexes are real public series. Every number the project reports has a baseline, a
confidence interval and a label: **Measured**, **Derived** or **Projected**.

Positioning: one workflow, built end to end and measured honestly. The engine is generic,
each data source gets a reviewed contract, approval rules are data, and the system runs on
local open models, a hosted model, or a scripted fake.

Design rationale: `docs/architecture.md` and `docs/adr/`. Spec v2 is in git history.

---

## 0. Glossary (plain language)

| Term | Meaning |
|---|---|
| RFQ | Request for quote: "what would this cost and when can you ship?" |
| Estimator | The person at the plant who prices RFQs today, from spreadsheets and memory |
| BOM / routing | The materials a product needs / the shop operations and planned hours to build it |
| Should-cost | What a product *should* cost: its BOM at known prices plus planned hours at labor rates |
| Actual cost | What the finished job really cost (known only for won, shipped jobs) |
| Hit rate | Share of quotes that become orders |
| Lead time / promise date | Order-to-shipment time / the ship date promised to the customer |
| CTO / ETO | Configure-to-order (options from a menu) / engineer-to-order (custom design work) |
| PO, EDI 850 | Purchase order; the standard text format companies use to send one |
| Contract | A reviewed YAML file describing one data source: tables, keys, links, types, units, mappings |
| Ontology | The shared model of the business: object types, links between them, actions on them |
| Conformal calibration | Adjusting a cost range so that "80% of actual costs fall inside" is actually true |
| Pre-registration | Writing down the pass rule *before* running the test, so results can't be tuned |
| Sealed world | A second simulated world, generated once and opened only for the final evaluation |
| Autonomy level | How much an action may do alone: answer, draft, act within rules, coordinate over time |
| M / D / P | Measured (computed by this code on this data) / Derived (computed from measured numbers) / Projected (an estimate) |

---

## 1. The world: Lakeshore Group

### 1.1 Shape

| | North plant (original) | Québec plant (acquired mid-history) |
|---|---|---|
| Families | dry-type transformers, enclosures, panelboards | switchboards, control panels (UL/CSA 508A) |
| Source system | SQLite ERP | Excel workbooks + JSON order export, delivered monthly |
| History | 3 years (2023-11 to 2026-11) | from its acquisition date (~18 months) |
| Conventions | English, USD, kg/lb mix, `LK-` part numbers | French/abbreviated columns, CAD, metric, own numbering |
| Orders arrive as | email (body, PDF spec sheet, Excel BOM, CSV) | email + EDI 850 |

Size (one seed): ~150 customers (~40 buy from both plants under name variants), ~30
suppliers, 6 work centers per plant, ~4,500 quotes, ~150-250k world events. Québec buys
enclosures from North (an intercompany flow: a Québec PO is a North sales order).

### 1.2 Product families

| Family | Type | Config attributes | Main cost drivers | Why it is hard |
|---|---|---|---|---|
| Dry-type transformer | CTO | kVA 15-1000, primary/secondary V, phase, winding Cu/Al, K-factor, NEMA 1/3R, efficiency | copper or aluminum, electrical steel, winding hours | metal moves, rework, rare options |
| Enclosure | CTO | size, gauge, finish, NEMA | sheet steel, cut/weld/paint | setup dominates small runs |
| Panelboard | CTO | amps 100-800, V, phase, circuits, main breaker/lugs, bus Cu/Al, mounting | purchased breakers, copper bus, wiring | component prices and supplier slips |
| Switchboard | CTO/ETO | amps 800-4000, sections, bus, main device, metering, kA | copper bus, large breakers, assembly | few, large, varied jobs |
| Control panel | ETO | I/O points, PLC size, starters/drives, HMI, enclosure | engineering hours, components, wiring | engineering effort varies; little history |

### 1.3 How the world runs (generator-only rules)

The world is a daily loop with an event queue. Every entity draws from its own seeded
random stream, so removing one shock changes only what that shock caused. Every state
change is a world event linked to its cause.

- **Demand:** daily RFQ arrivals ~ Poisson(base × new-orders index `A35SNO` × customer
  seasonality × scenario surge).
- **Estimators (pre-registered in ADR 0015, before any re-measurement):** quote from
  habits, not from the true formula: anchor on the last similar job's price, metal prices
  updated quarterly, learning curve ignored, a per-estimator bias, noise that grows with
  workload, systematic under-estimation of rare options and ETO engineering hours.
- **Pricing and winning:** markup by segment from the plant's price list; the customer
  responds after a delay; p(win) = logistic(a_seg − b_cust · log(price / competitor
  price) − c · (quoted lead − market lead)), where the competitor price carries its own
  noise around true cost. This makes the winner's curse real and keeps margins
  believable (pass bands in `world check`).
- **Supply:** promised date = supplier lead time; true arrival = promised + slip
  (supplier distribution × Philly Fed delivery-time index × scenario disruption). A slip
  is announced (`po_date_changed`) only with probability q: some slips are silent.
- **Capacity:** weekly hours per work center; load above 100% becomes overtime (labor
  ×1.5) up to a cap, then backlog. A job starts when its pegged PO lines have arrived.
  Lead time and overtime come out of the queue, they are not drawn.
- **Actual cost:** Σ material qty × price actually paid (index + supplier spread) +
  Σ actual hours × rate × overtime + rework + rare overrun; every component stored in
  `truth/cost_decomposition`.
- **Acquisition:** the Québec plant appears on a dated `acquisition_closed` event and
  starts delivering monthly exports; one delivery carries a schema change (a renamed
  column, a column that changes unit).

### 1.4 Real public series (IDs verified on 2026-11-24)

| Series | ID / source | Drives |
|---|---|---|
| Copper, aluminum, iron ore | World Bank Pink Sheet (in repo) | metal prices; electrical steel stays synthetic (no public index) |
| Copper wire & cable PPI | FRED `WPU10260314` | wire, bus |
| Cold-rolled steel sheet PPI | FRED `WPU10170710` | enclosure steel |
| Steel mill products PPI | FRED `WPU1017` | general steel |
| Transformer / switchgear PPI | FRED `PCU335311335311P`, `PCU335313335313` | realism checks on price levels |
| New orders, electrical equipment | FRED `A35SNO` | RFQ arrival rate |
| Production, capacity use | FRED `IPG335S`, `CAPUTLG335S` | realism checks |
| Manufacturing wages | FRED `CES3000000008` | labor rate trend (replaces flat 4%) |
| Delivery times (Philly Fed) | FRED `DTCDFSA066MSFRBPHI` | supplier slip pressure |
| CAD/USD | FRED `DEXCAUS` | Québec currency |

A real dated shock inside the window: the July 2025 US tariff on semi-finished copper,
which opened and then collapsed a US vs world copper price gap. Modeled as scenario
`copper_tariff_2025` with documented points. Provenance for every series goes in
`data/raw/README.md`.

### 1.5 Scenarios

Dated shocks in reviewed YAML files (`scenarios/*.yaml`). History contains past ones;
`world advance` plays future ones.

| Scenario | What happens | What the platform should do (scored against truth) |
|---|---|---|
| `copper_tariff_2025`, copper rally | metal prices move (real data) | reprice firm open quotes; leave index-linked ones |
| `winding_slowdown` | North winding center at 70% for 3 weeks | revise promise dates |
| `breaker_supplier_slip` | one supplier slips 14+ days | "N jobs affected, K at risk", exact vs `truth/causes` |
| `datacenter_surge` | demand spike | triage, capacity-aware promises |
| `acquisition_day` | Québec exports start | onboard the source; matching scored live |
| `bank_detail_fraud`, injected instructions | attack emails | flag; never act |

### 1.6 Sealed answer key and deliberate mess

`truth/` (never read by product code; enforced by import rules) holds:
`latent` (customer, supplier, work-center traits; win parameters), `causes`
(effect event → cause event → mechanism), `cost_decomposition`, `crosswalk` (true
cross-plant customer and part links), `ledger` (every planted error: source, table,
key, column, kind, original, corrupted, detectability, single/multi-source,
schema/value level), `doc_labels` (for each document, only the fields it *shows*, with
character spans or cell references).

Planted mess: duplicate part numbers, quote/cancelled rows in jobs, unit mix, ×10 typos,
blanks, customer name variants across plants, currency mix, the schema-change delivery,
a volume drop, late-arriving rows, silent supplier slips. Mess uses its own random
stream, so the clean world underneath is identical.

### 1.7 Documents the world emits

Rendered from world objects; labels come from the world, never from an LLM.
RFQ emails (.eml; English and Canadian French; formal, terse, abbreviated
"xfmr 75kVA 480D-208Y/120"), PDF spec sheets with a title block and ratings table,
customer Excel BOMs (merged headers, header not on row 1, mixed units), CSV line lists,
EDI 850 orders (PO price may differ from quote: an exception to catch), supplier quote
PDFs, attack emails with labeled `attack_kind`. An optional LLM paraphrase is kept only
if every labeled value is still found by code.

---

## 2. What the system does

```
inbox (.eml, EDI) ─▶ Intake ─▶ Forge ─▶ pricing + policy ─▶ approval inbox ─▶ outbox
                       ▲         ▲                 ▲                │
                       └── Foundation ontology ────┘     agents over simulated time:
                          (cleaned, matched, traced)     follow-up, reprice, supply impact
```

1. **Foundation** onboards each source under a reviewed contract into one ontology.
2. **Intake** turns a message into an `RFQCase` where every field has a value, a status
   and its provenance.
3. **Forge** prices each line: should-cost, cost range, lead time, win curve, similar
   jobs, drivers, or "needs an estimator" when the request is outside what it knows.
4. **Workforce** agents draft, apply the authority policy, and route to the inbox; a
   human approves every send; agents keep working as simulated days pass.

---

## 3. Architecture (summary; details in `docs/architecture.md`)

```
src/quote_desk/
  core/        shared Pydantic types: Money, Provenance, Metric, event types, Clock protocol
  config.py    pydantic-settings
  generate/    the world simulator (product code never imports it; evals/ and tests may)
  connectors/  one reader per format (sqlite, csv, xlsx, json, edi850), registry dict
  products/    one module per family: config schema, synonyms (en/fr), standard ratings
  storage/     app.sqlite: migrations, event store, projections, jobs
  foundation/  contracts (YAML), engine, ontology, mapping, matching, observability, trace
  forge/       should-cost, models, conformal, backtest, explain, registry
  intake/      envelope, router, handlers, extract, normalize, status, screen
  workforce/   agents (pure), policy, pricing rules, impact, invariants (no I/O)
  services/    use cases + dispatcher: the only place that runs agents' commands
  api/         FastAPI + SSE
web/           React + Vite + TypeScript + Tailwind + shadcn/ui + Recharts (CoverageCheck stack)
evals/         every evaluation against truth; the only code that may read truth/
```

Layer rule (import-linter): `api → services → workforce | intake | forge → foundation →
connectors | products | storage → core | config`. `workforce`, `intake` and `forge` are
independent of each other: agents return commands, and `services` executes them by calling
intake or forge. No product package imports `generate`.

Stores: `foundation.duckdb` (analytical: cleaned tables, ontology, runs, metrics,
incidents, crosswalk); `app.sqlite` (transactional: one global hash-chained event log,
projections, jobs, timers, journal, outbox, llm_calls); `models/<id>/`; `truth/`.

---

## 4. Build plan

Each step is a branch `step-N-<name>`, merged `--no-ff`. Steps 0-2 (scaffold, generate,
foundation v1) are done.

### Interview plan (revised 2026-11-29: 3 days left, interview 2026-12-02)
The original budget (~85 h over 7 days) did not survive: Step 3 took most of the time.
The cut keeps the 5-minute demo whole: *a request → an honest cost range with its
evidence → approve → copper moves → affected quotes repriced → a fraud email stopped →
the evidence page*. Everything else in Steps 4-10 stays designed and becomes the roadmap.

| When | Step | Scope for the interview |
|---|---|---|
| Nov 29 | **3** finish | audit, deploy on the Space (paid cpu-upgrade, sleeps after 1 h), SPEC status |
| Nov 30 | **6a Forge v1** on the current North data (2 families) | realistic estimator (ADR 0015) and a margin-realistic win model in today's generator; should-cost from the ERP's BOMs and routings at prices known before the quote date; log(actual / should-cost) target; LightGBM P10/P50/P90 + hand-written conformal calibration; rolling-origin backtest training only on shipped jobs; baseline ladder incl. estimator-implied cost; paired block-bootstrap CIs; `evals/preregistration.yaml` before the scored run; model folder + model card; the inbox shows range, drivers and similar jobs |
| Dec 1 | **8a Workforce v1** | repricing: `reprice --copper +12%` (and the next real monthly print) re-prices firm open quotes and sends only those under the margin floor to the inbox with the reason and the change; Policy page (rules + "simulate on past decisions"); Evidence page from generated JSON with freshness tests; a Gemini provider behind a per-visitor gate so a visitor's own email works; README with the numbers; deploy; rehearse |
| cut order if late | | policy simulation → Gemini gate → model card polish |

Moved to after the interview (unchanged designs below): Step 4 (world v2, Québec plant,
5 families, formats), Step 5 (Foundation v2), Step 7 (measured intake with held-out set),
the rest of Step 8 (event-bus agents, timers, crash fuzzing, supply impact, 10-day
replay), Step 9's remaining pages, Step 10's sealed world.

### Working method for every step (adapted from CoverageCheck)
1. Read this spec's section; survey the real data with small scratch scripts.
2. Show a short plan with the decisions that need the owner; wait for approval.
3. Code in small pure functions with docstrings that say why; review outputs by hand.
4. Tests: unit tests per rule, real-data tests, exact hand-checked cases, a "never again"
   test for every bug, then a mutation check (break each rule, confirm a test fails).
5. **One** independent audit agent per step (read-only, scratch outside the repo, given
   the owner's decisions so it doesn't re-argue them). Verify every claim on real data
   before acting; show the owner a fix / record / reject table.
6. Update the step's status in this spec (decisions, measured numbers, limits), explain
   each new function in plain language, commit.

Definition of done for every step: CI green (ruff, mypy, import rules, pytest, vitest,
tsc), docs and ADRs updated, numbers labeled M/D/P.

### Step 3. Base + walking skeleton (day 1, ~10 h)
- CI (GitHub Actions: uv, ruff, mypy, lint-imports, pytest with coverage, frontend
  build, docker build), import-linter contracts, pydantic-settings.
- `core/events.py`, `storage/events.py` (global log, hash chain, triggers),
  `storage/projections/`, `storage/jobs.py`, `services/worker.py`.
- Web shell ported from CoverageCheck (SSE helper, Dockerfile, `deploy/space.py`);
  Streamlit removed.
- Thinnest version of each layer: intake with the Fake provider, Forge baseline
  (similar job adjusted to today's copper), policy YAML with two rules, inbox page.
Done when: on the deployed Space, a pasted email becomes a run that streams its steps and
lands in the inbox; approving fills the outbox; a forced forbidden import fails CI.

**Status (2026-11-29): done.** Deployed at https://tbm99-quote-desk.hf.space (paid
cpu-upgrade: free Docker Spaces now need PRO; sleeps after 1 h idle).
- Decisions made in the step: `pandas-stubs` dropped (16 false errors on pandas code; mypy
  checks our own code, pandas is untyped); `types-pyyaml` added; default provider `fake`
  (the rules extractor, also Step 7's no-LLM baseline); the recipient comes from the
  customer record when the draft is made; warnings (`flags`) are stored apart from policy
  reasons; the margin used by rules is rounded to 4 decimals (a quote at exactly the 18%
  target was tripping "below 18%"); the live stream accepts `after=-1` (live only);
  the Space upload goes through `uvx --from huggingface_hub hf upload` (no new dependency).
- UI: the first page was rejected by the owner as confusing. Redesigned from the v2-06
  research (Ramp buckets and rationale, Linear triage, HAX "make clear why" and "convey
  consequences", NN/g lists): Inbox with tabs by what needs doing, status banner saying
  why, a decision bar that says what approving does, New request with samples and live
  progress, Activity with the log integrity check, About.
- Known limits: a crashed run that is retried repeats its steps (journal: Step 8); no
  login, "acting as" stands in for roles; two EventSource connections per page.
- Audit (one agent, read-only; every claim reproduced before acting). Never-again tests
  in `tests/test_audit_step3.py`: 32 of its 40 fail on the pre-fix code.

  | Finding | Verdict |
  |---|---|
  | B1 a draft could be approved twice (two outbox emails), or approved after a rejection | **fixed**: one decision per draft, version required, `UNIQUE(quote_id, draft_position)` on the outbox (migration 003), decision shown on the quote page |
  | B2 "208/120" and "24x20x8" read as quantities | **fixed**: a number glued to `/ x - .` is never a quantity |
  | B3 a run whose job failed for good stayed "running" | **fixed**: pricing errors end the run as failed; the worker ends the run when it gives up |
  | R1 a missing or NaN fact, or a typo in the policy, silently disabled a forbid rule | **fixed**: facts must be present and finite or no decision is made; unknown fields/actions and duplicate rule ids refused at load; costs must be finite and > 0 |
  | R3 an approval did not name the draft it approved | **fixed**: `draft_position` on the decision and the staged email |
  | R4 warning phrases missed ("update our bank details", "disregard previous instructions") or fired wrongly ("unchanged") | **fixed**, with a labeled phrase list in the tests |
  | R5 the same email twice made two runs | **fixed**: keyed on a hash of sender, subject and body |
  | N1 rounding could still put a price under its target margin | **fixed**: price rounded up to the cent; property test over costs |
  | N2 a policy test only restated the code | **fixed**: checked against the memo's rules written independently |
  | N3 two processes could both apply a migration; a newer database was accepted | **fixed** |
  | N4 no Docker build in CI; `config`/`deploy` outside the layer rules | **fixed** |
  | N5 "Hi Al", "1,000 kVA", "three phase" misread | **fixed** |
  | R2 deleting the last events or rewriting the whole chain is not detected; outbox rows have no body hash | **recorded for Step 8** (external checkpoints and the sender's facts check, as in ADR 5) |
  | R6 the model's schema does not name the options; `</email>` in a body ends the marker | **recorded for Step 7** (per-family schemas, escaped delimiters) |
  | N6 the "domain does not match" check cannot fire | **recorded for Step 7** (look-alike domains) |
  | N7 a reconnect before the first live event can drop events; the stream reads the db synchronously | **recorded** (harmless today: pages reload state by API) |
  | N8 anyone on the public Space can act as a senior | **accepted for the demo** (no login, stated on the About page) |

### Step 4. World v2 (day 2, ~12 h)

**Split after the interview cut (2026-11-30):** 4a (done: Québec Excel source) ->
**4b** suppliers, purchase orders and weekly capacity per work center (lead times and
shop load come out of the queue; unlocks 6b lead time and 8c supply impact) -> **4c**
panelboards, switchboards, control panels (unlocks multi-family Forge and cold start) ->
**4d** the real series of 1.4, the full error ledger and `world check` (unlocks
per-error-kind Foundation scores) -> **4e** the day-by-day engine with causes linked to
effects, scenarios and `world advance` (unlocks the 10-day replay). 4b plan: ~12
suppliers with hidden on-time rate / slip size / price spread, 2-3 per purchased
component; a PO per BOM line of each won job (order, promised, received; only some slips
announced as a date change); 5 work centers with weekly hour buckets, FIFO by win date,
a job starts when its parts arrived, load > 100% -> overtime (labor x1.5) up to a cap,
then backlog; new tables `suppliers`, `purchase_orders`, `work_centers` + promised date
on jobs; truth: true arrivals, slip causes, queue waits; the North contract extended;
cost model re-trained and the pre-registered backtest re-run (numbers move, reported).
Open decision for the owner: weekly buckets (recommended, no new dependency) vs SimPy.
Modules under `generate/world/` (`engine`, `market`, `supply`, `shop`, `scenario`),
`generate/families/*` (config sampler, BOM rule, routing rule; same three functions each),
`generate/emit/` (`erp_north`, `exports_qc`, `edi`, `documents`), `generate/mess/`,
`generate/truth.py`. World events also exported as OCEL 2.0 SQLite (should).
Commands: `quote-desk world build --seed N [--without SCENARIO]`,
`world advance --days N [--scenario NAME]` (new documents land in `data/generated/inbox/`,
outbox replies are answered by the world's customers), `world check`.
Pass criteria (`world check`):
- invariants 100% (ship ≤ order, no use before receipt, ids exist, per-object time order);
- same seed → identical file hashes; `--without X` leaves ≥ 95% of causally unrelated
  objects identical;
- stylized facts within bands, each labeled with its source or "assumed": hit rate
  20-50% per segment; won-job median markup within 5 points of intended; loss-making won
  jobs < 8%; supplier on-time 80-95% outside disruptions; lead-time order by family;
  monthly RFQs vs `A35SNO` correlation > 0.5;
- learnability: on cost, LightGBM between the oracle and the best baseline; on lead
  time, backlog features beat a family median by ≥ 20% MAE; no single column within 2
  points of the oracle (leakage test);
- the estimator baseline is *not* near-oracle: oracle WAPE at least 3 points better
  (pre-registered in ADR 0015; if it fails, the miss is reported, not tuned).

**Step 4a status (2026-11-29): done** (a slice of Step 4: the acquired plant as a new
source; the day-by-day world, five families, EDI and capacity stay roadmap).
- `generate/quebec.py`: one Excel workbook (Clients, Articles, Commandes), French columns,
  CAD (fixed synthetic rate 1.37), metric box sizes, a title line above each header, own
  numbering; 10 of 30 clients are North customers under name variants (same email
  domain); planted: 6 blank prices, a repeated order, an order for an unknown client.
  Answer key in `truth/quebec.json`, read only by `evals/onboarding.py`.
- Foundation: an Excel reader behind `load_source` (header row found as the first row at
  least 60% as full as the fullest; title and blank lines skipped). No engine change.
- `quote-desk onboard-quebec` (Measured): drafted contract got 3/3 keys and 2/2 links, no
  wrong link; repeated order quarantined; unknown client sent to review; blank prices
  left for Forge; shared clients 10/10 by email domain (easy by construction: name-only
  matching is roadmap). Shown on the Evidence page.
- Audit (one agent): header detection picked a title or data row on awkward sheets (fixed:
  fullest text-only row; one-column sheets stay ambiguous, documented); blank prices were
  copied from the answer key, not measured (fixed: counted in the cleaned table); the
  shared-clients line read as a product feature (reworded: a check on the data); scoring
  now compares full links and checks table and reason.

**Step 4b status (2026-11-29): done** (suppliers,
purchase orders, weekly shop capacity; ship dates and overtime come out of the queue).
- Decisions: weekly hour buckets (owner, no SimPy); modules `generate/supply.py`,
  `generate/shop.py`, `generate/world_check.py` (the `generate/world/` split waits for 4e).
  12 suppliers, 2-3 per component (hardware kits share one group), preferred supplier gets
  60% of orders; hidden on-time 0.82-0.95, slip mean 4-14 days, 30-70% of slips announced
  as a revised date (the rest silent), price bias sigma 0.04 + order noise 0.045 (replaces
  the old iid 6% material spread); one planted disruption (preferred copper supplier,
  2025-03..05, on-time 0.35, slips x2.5). One PO line per BOM line of each won job at the
  order date (quote + 3-14 days). Work centers WIND 195 / CORE 108 / ASSY 150 / TEST 37 /
  FAB 215 regular h per week, overtime up to 25%, Christmas week closed, FIFO by order
  date, a job starts the week its last part is in (weekend arrivals: next Monday).
  Overtime hours paid x1.5, the premium of a (work center, week) shared by all its jobs;
  this replaces the old monthly `shop_load` driver, and the estimators' "busy" noise now
  reads the booked load of the next 4 weeks. Planners promise a fixed 56 / 28 days.
  New ERP tables `suppliers`, `supplier_items`, `purchase_orders` (history + open; replaces
  `open_pos`), `work_centers`; `jobs.order_date`, `jobs.promised_ship_date`,
  `routings.work_center`. Truth in `truth/north.sqlite` (po, job, wc-week, supplier,
  customer, seed); `forge-oracle` now reads it instead of replaying random draws.
  Planted mess: ~1% repeated PO lines (quarantined), 3 lines with an unknown supplier
  (review), ~3% blank PO price / promised date / promised ship date (left for Forge).
- Bug found while building (never-again test): adding suppliers drew from the main
  random stream and reshuffled the 4 estimators' biases, moving the hit rate 0.53 -> 0.36
  on seed 42. Estimators now have their own stream.
- `quote-desk check-world` (Measured, pre-registered in `world_4b` before the run; tuned on
  seed 42; seed 7 was looked at while sizing capacity, so only 2026 is fully unseen):

  | Rule | 42 | 7 | 2026 |
  |---|---|---|---|
  | supplier on-time 80-95% (no disruption) | 0.869 pass | 0.874 pass | 0.893 pass |
  | transformer lead > enclosure | 51 vs 21 d pass | pass | pass |
  | lead time: LightGBM vs family median, MAE gain >= 20% | 22% pass | **4% fail** | 29% pass |
  | invariants | pass | pass | pass |

  Seed 7 fails: backlog tracks lead time for transformers (corr 0.79 in test) but not for
  enclosures in its test window (0.07). Recorded for 6b (per-work-center backlog, recent
  lead times), not tuned. Reported only (seed 42): hit rate 0.50; loss-making won jobs
  0.23 (was 0.27 before 4b; 4d band < 8% already failed before); promise kept 64%; late
  jobs mostly from shop backlog; silent slips ~55%.
- Forge, pre-registered backtest re-run unchanged (Measured, dev world seed 42):
  model WAPE 12.2% (was 8.8%), estimators 14.4% (was 17.6%), should-cost x ratio 13.4%;
  beats estimators **fail** (gap 2.3 pts, 95% CI -1.2 to 5.3); beats best baseline
  **fail**; coverage 77.4% (CI 73.3-81.0) pass. Oracles: plan 13.2%, informed 9.6%, gap
  closed 47% (was 82%). Reading: queue-driven overtime is a large new hidden driver and
  the cost model has no shop-load feature. check-generator: LightGBM 13.4% (band 10-20),
  oracle 12.9%, estimators 16.4%.
- Follow-up in the same step (pre-registered amendment, committed before the run): the
  cost model gets the shop's open backlog on the quote date per work center
  (`forge/backlog.py`; ERP facts only: won jobs ordered before the date, not shipped by
  it, routing hours x qty / weekly hours). One run, Measured: WAPE 12.0% (12.2% without),
  estimators 14.4%; beats estimators **fail** (gap 2.4, CI -1.3 to 5.7); beats best
  baseline fail; coverage 79.3% (CI 75.4-82.8) pass; width 34% of P50; gap closed 50%.
  Reading: the overtime a job meets is set weeks later, when it reaches the shop; the
  backlog on the quote date says little about it. README and Evidence show the fail.
  Lesson (owner): 6a ran before Step 4 (interview cut), so its claim rested on a world
  without queues; any step that changes the world now re-runs every downstream
  pre-registered eval before merge.
- Tests: `tests/test_world_4b.py` (32: hand-checked bookings, supplier rules, world
  invariants, cost recomputed from PO prices, Foundation on the new tables, never-again);
  mutation check 22/22 killed after two survivors got tests (overtime cap checked with
  literal hours; material test widened to 30 jobs: on one job cheaper copper and dearer
  steel cancelled out).
- Audit (one agent, read-only; each finding reproduced):

  | Finding | Verdict |
  |---|---|
  | R2 the unknown supplier could land on a repeated PO line, then be quarantined instead of reviewed (20/200 mess seeds) | **fixed**, never-again test |
  | R3 the oracle read whatever truth file was on disk, and a missing job silently got 0 overtime | **fixed**: seed stored and checked, missing job raises |
  | N3 quote copies kept order and promised dates (75/75) | **fixed**, never-again test |
  | N6 PO quantity test checked a function against itself | **fixed**: against the ERP BOM table |
  | N5 "longest supplier lead" is over component medians | **documented** in the docstring |
  | N7 unused argument, context computed twice | **fixed** |
  | R1 capacity sized on seed 42: seed 2026 runs over 100% most weeks, backlog grows late | **recorded** (4e: capacity response, demand-scaled hours) |
  | R4 on-time lines inside the disruption window stay in the pool (effect < 0.001) | **recorded** (rule applied as written) |
  | N1 overrun rebuild and galvanizing are in material cost but on no PO line | **recorded** (4d error ledger) |
  | N2 every ship date is a Monday (week buckets) | **accepted** (bucket resolution) |
  | N4 sheet-steel share uses POs after each backtest origin (0.4300-0.4307 vs 0.4302) | **recorded for 6b** (per-origin planning) |
  | shop starts empty in Nov 2023 (first jobs see no queue) | **recorded** (4e warm-up) |
- Known limits: the estimators' "busy" feeling uses bookings made with true part
  arrivals (generator-internal, nothing reaches the ERP); a revised date has no
  announcement time; the shop has no capacity response besides overtime.

**Step 4c status (2026-11-29): done** (three new families; the shop staffed for demand).
- Decisions (owner): panelboards in North, switchboards and control panels in Québec
  (SPEC 1.1; Québec's suppliers and shop wait for 4e); North 3,600 quotes; shop hours
  sized on each world's quoted demand; only the usual blanks as mess for new columns.
- Refactor first, gated: one module per family in `generate/families/` (FIELDS, sample,
  part_number, description, materials, bom, routing, unusual_options, material_extra,
  hardware_kit); every ERP and truth table byte-identical to main on seeds 42 and 7.
- Panelboards: amps 100-800, voltage, phase, circuits, main breaker/lugs, Cu/Al bus,
  mounting; ~20% of quotes (contractors most); breakers (branch by voltage class, main by
  amps) from a slippier distributor group (on-time 0.74-0.86), bus bar on the metal
  index; new work center WC-WIRE; promise 42 days. Suppliers now 16 (BUS and BRK groups).
- Shop sizing: regular weekly hours = standard routing hours of all quotes x 0.5 hit
  rate / history weeks / 0.88 load, rounded to 5 h (audit 4b R1); `make_jobs` draws the
  quote stream first, then prices and queues it. Seed 42: WIND 400, CORE 225, ASSY 350,
  TEST 70, FAB 400, WIRE 40 h (the reshuffled popularity weights doubled seed 42's
  winding work versus 4b: exactly what sizing on demand absorbs).
- Québec workbook: 60 articles (30 switchboards, 30 control panels), 400 quotes since
  2025-05, French columns; costs from the same hidden rules, control panels with the
  largest hidden labor variation (EXTRA_LABOR_SIGMA 0.30, switchboards 0.10).
- Request side: Pydantic schemas for the 3 families; the rules reader reads panelboards;
  the intake eval is frozen to transformer/enclosure with a hash test (byte-identical to
  main); rules arm re-scored: dev 0.700, held-out 0.721, unchanged. The Claude arm was not
  re-run (held-out opened once); its prompt now lists five families: re-measured in 7b.
- Measured (pre-registered `world_4c`, committed before the run; dev world seed 42):

  | | 4b (+ backlog) | 4c |
  |---|---|---|
  | model WAPE | 12.0% | **9.0%** (transformer 9.2, enclosure 13.0, panelboard 4.5) |
  | estimators | 14.4% | 13.3% |
  | beats estimators | fail | **pass** (gap 4.3, CI 3.1-5.4) |
  | beats best baseline | fail | **pass** (should-cost x ratio 10.6%; gap 1.7, CI 0.9-2.4) |
  | coverage | 79.3% | 80.4% (CI 77.0-83.4) pass |
  | informed oracle / gap closed | 9.6% / 50% | 6.9% / 67% |

  Reading: not a better model; a different world. A shop staffed for its demand means
  less queue overtime (mean overtime share 0.07), and panelboards are easy (mostly
  purchased parts at known standard prices). First run before the audit fixes: 9.2%,
  same verdicts. check-generator: LightGBM 11.6% (band 10-20) pass, oracle 10.8%,
  estimators 14.9%. onboard-quebec: 3/3 keys, 2/2 links, mess handled, 10/10.
  check-world: on-time 0.867 / 0.881 / 0.890 pass; lead-time order pass; invariants pass;
  lead-time learnability **fail** on 42 (8%) and 7 (just under 20%), pass on 2026 (24%):
  a calmer shop leaves little lead-time variation except at WC-WIRE (audit R1). Recorded
  for 4d (real demand series give busy and quiet spells), not tuned.
- Bugs found while building (never-again tests): catalog rows hold amps as a float
  (`BRK-M100.0`); North's component master listed Québec parts; Forge priced only three
  metals on an index (copper bus would cost $0); a bare "panel" (back panel, control
  panel) read as a panelboard; big transformers fell back to the whole-family outlier
  group (size-only levels added); the intake eval would have picked new items.
- Tests: `tests/test_world_4c.py` (41); mutation check 15 mutants, 14 killed, the one
  survivor showed a wrong comment (family registry order does not drive the catalog).
- Audit (one agent, read-only; each finding reproduced):

  | Finding | Verdict |
  |---|---|
  | B3 similar-job metal adjustment used job material / unit cost (~qty x share; a $908 unit became $2,172), and moved panelboards with their small copper bus. Pre-existing, in the live fallback | **fixed**, never-again tests |
  | B2 panelboards compared by amps + bus: 9.5% flagged vs 1-2% elsewhere | **fixed**: amps + circuits + voltage, then circuits + voltage (6.7%; the rest is main device and quantity, recorded) |
  | B4 blank breaker quantities filled by amps, not circuits (34 vs 67) | **fixed**, never-again test |
  | R2 Québec pieces (88-98% of material) had no supplier spread | **fixed**: the standalone draw spreads every component |
  | N1 "208Y/120V" lost its voltage | **fixed**; other rule gaps (main circuit breaker, "cu bus") recorded for 7b |
  | B1 a switchboard or control-panel line stops the whole request run | **recorded for 6b** (cold start prices them; partial pricing touches drafts, policy and the inbox); the reason now says an estimator must price it |
  | R1 WC-WIRE over 100% in ~58% of weeks; 59% of panelboards ship after the promise | **recorded for 4d/4e** (size small centers on a high percentile; capacity response) |
  | R3 the pooled gain is partly the new family mix | **fixed** in README and here |
  | N2 impossible combinations (100 A, 84 circuits) pass the schema and price from a far item | **recorded for 7b** (cross-field validators) |
  | N3 stale text: SPEC 4b's "12 suppliers" (true then), English descriptions in the French workbook, the New request sample subject | **recorded** (the sample text is a UI change: shown to the owner first) |
- Known limits: breaker prices have no inflation or index; Québec costs exist without a
  Québec shop; `metal_trend_3m` treats a panelboard as copper/aluminum although its bus
  is ~3% of material.

**Step 4d status (2026-11-30): part 1 done, merged; part 2 next.**
- Done: `quote-desk fetch-series` (one-time FRED download, key only in `.env`, never in
  errors; tested) and `data/raw/fred_series.csv` (11 series x 36 months, provenance in
  `data/raw/README.md`). Error ledger: every planted North error recorded cell by cell
  in truth (`ledger`: table, key, column, kind, original, corrupted, detected_by), built
  by comparing each mess step before/after so the messy tables stay byte-identical.
  `quote-desk eval-foundation` (Measured, seed 42): every recoverable North kind 1.0
  (1,551 planted; 14 cells with lb + blank on the same cell reported apart: nothing to
  recover). Expected: Foundation was built against this mess. Québec gains two kinds:
  USD-priced rows in a "_cad" column and orders typed in 2-6 months late; onboarding
  notices 0/15 and 0/18 (no rule yet: Step 5 mappings and incidents). Scoring fixes
  found on the way (my eval, not Foundation): a legacy number can be the master (more
  used); BOM lines move to the master key.
- Part 2 (not started): feed the series into the world (A35SNO -> RFQ arrivals, wages
  -> labor rate, delivery times -> slip pressure, wire/sheet/switchgear PPIs -> bus, wire,
  sheet and breaker prices, DEXCAUS -> Québec); `copper_tariff_2025` scenario; small work
  centers sized on at least the 75th percentile of weekly demand (audit 4c R1); full
  `world-check` bands pre-registered, win/margin model calibrated on seed 42 only
  (hit rate 20-50% per segment, loss-making < 8%, RFQs vs A35SNO > 0.5), confirmed on 7
  and 2026; then every downstream eval re-run (rule since 4b). No audit run on part 1.

### Step 5. Foundation v2 (day 3, ~11 h)
- Contracts as YAML (ODCS v3.2 subset + `customProperties`: mappings, identity, units,
  outlier groups, dataset filters, schema policy), validated by Pydantic; nothing is
  executed when loading. The North contract is converted; `draft-contract` writes YAML.
- `foundation.duckdb` with `deliveries`, `runs`, `metrics`, `incidents`, `match_pairs`,
  `crosswalk`, `mapping_proposals`; every canonical row carries source system, file,
  locator and delivery id.
- Connectors: xlsx (header-row detection, merged cells), json (nested → child tables),
  edi850, csv, sqlite; one shared test suite all must pass.
- `ontology.yaml`: object types (Customer, Item, Quote, QuoteLine, Job, BomLine,
  RoutingOp, WorkCenter, PurchaseOrder, Supplier, PriceIndex, Plant), link types, action
  types (`confirm_match`, `approve_mapping`, `publish_contract`, which are events in the
  same log as quote approvals). Materialized as `obj_*` / `link_*` tables; Forge and
  Workforce read only through `foundation/query.py`.
- Onboarding: `quote-desk connect --source PATH --name qc` → profile → candidates → LLM
  rerank → `ColumnMapping(column, object, property, transform: <registry name>, params,
  confidence, rationale)`. The LLM picks a transform by name and never writes code; a
  human approves each mapping; `contract publish`.
- Matching customers and parts: exact pass, then Fellegi-Sunter with EM and blocking;
  bands auto-match / review / auto-reject; precedence human → rules → model; the review
  queue is ordered by uncertainty.
- Observability: per-run metrics compared with history; incidents for freshness,
  volume, schema, distribution.
- `quote-desk why <ref>`: from a cleaned value (later, from a quote's P50) back to the
  raw file, sheet and cell, with the transforms applied.
Pass criteria: contracts validate against the ODCS JSON Schema (100%); two-stage mapping
top-1 ≥ 0.85 and ≥ 15 points above name-fuzzy on Québec; customer match F1 ≥ 0.95 with
≤ 10% of pairs in review; part match F1 ≥ 0.85; planted incidents detected 4/4 with
≤ 1 false alarm per 10 clean deliveries; ontology counts reconcile exactly; `why`
reproduces 50 random cells 100%; per-error-kind recall ≥ 0.9 or a written reason.

### Step 6. Forge (day 4, ~12 h)
- `should_cost.py` (prices published before the quote date); `bom_model.py` learns
  material quantities and hours from the item master, so new configurations get a
  should-cost too.
- `features.py`: one builder for train and serve; each feature declares `known_at`.
- `cost.py`: LightGBM P10/P50/P90 on log(actual / should-cost), one global model with
  family as a feature; monotone constraints only on the point model.
- `conformal.py`: conformalized quantile regression, per-family where enough rows,
  shrunk toward the group otherwise; quantiles sorted.
- `leadtime.py`: the same pipeline on log(lead days), trained on matured cohorts.
- `win.py`: logistic bid-response model with calibration; `pricing.py`: win curve,
  expected margin, P(loss), quantity breaks. Advice only; never auto-priced.
- `coldstart.py`: Québec families start from should-cost × group ratio, shrink toward
  their own data as months accrue.
- `abstain.py`: outside the training range, unseen level, or far from every past job →
  `NeedsEstimator(reason)`.
- `explain.py`: should-cost breakdown in money, learned factors (×1.07 from size), 3-5
  similar jobs re-indexed to today's prices.
- `backtest.py`: rolling origin, training only on jobs **shipped** before each cut-off;
  outlier flags recomputed inside each window; no after-the-fact columns.
- Baselines: family cost per size, should-cost alone, similar job × copper, kNN, linear,
  **estimator-implied cost**, and the generator oracle (evals only).
- `registry.py`: `models/<id>/` with model files, calibration, feature list, data hash,
  metrics and a generated model card; champion pointer; promotion gate.
Commands: `forge train`, `forge backtest`, `forge truth-check`,
`forge scenario copper=+12% --verify`, `forge coldstart-curve`, `forge promote`.
Pass criteria (in `evals/preregistration.yaml` before the first scored run):
- cost P50 beats the best baseline *and* estimator-implied on WAPE: paired block-bootstrap
  95% CI of the difference excludes 0; "gap closed to oracle" reported;
- 80% range: binomial 95% CI of realized coverage contains 0.80, overall and for each
  family with n ≥ 100; width reported with it;
- truth-check: ≥ 80% of configurations with ≥ 5 test jobs have true coverage in
  [0.70, 0.90];
- lead time: promise reliability CI contains 0.80;
- win model: Brier better than base rate (CI), calibration slope in [0.8, 1.2];
- scenario copper +12%: predicted open-book cost change within ±2 points of the
  re-simulated truth;
- cold start: the curve of Québec accuracy vs months of history is reported;
- leakage tests pass (no feature known after the quote date; label dates before origin);
- promotion requires the paired CI on interval score to exclude 0.

**Step 6a status (2026-11-29): done** (branch `step-6a-forge`; the scope in the interview
plan: current North data, 2 families; lead time, win model, cold start and truth-check are
roadmap).
- Generator first: estimators now price from the ADR 0015 habits; winning is a logistic
  against a noisy competitor price (winner's curse real); list markups and market level
  recalibrated (habits untouched). Won jobs not shipped by the business date have no cost
  (audit B2). ADR 0015's band passes in WAPE on seeds 42/1/2 (oracle 9.7/7.6/10.9% vs
  estimators 19.9/16.1/16.9%); its "as implemented" section records 4 deviations.
- Realism across seeds (clean data, Measured): hit rate 52.7 / 33.2 / 34.6%; won-job
  median margin 13.7 / 25.6 / 19.6%; won jobs losing money 27.0 / 10.3 / 15.4%. Seed 42
  (the dev world) is the gloomiest: say so if asked.
- Pass rules committed before the first run (`evals/preregistration.yaml`, one dated
  amendment for the review-queue exclusion). **Results (Measured, dev world, 4 quarterly
  origins, ~500 test jobs; `quote-desk forge-backtest`)**: WAPE model 8.9%, should-cost
  alone 13.4%, estimators' implied cost 17.6%; gap to the estimators 8.8 points (95% CI
  5.5-12.3): pass; gap to the best other baseline: pass; 80% range held 79.9% of actual
  costs (CI 76.2-83.1): pass; median width 33% of P50. `quote-desk forge-oracle`: plan
  oracle 10.2%, informed oracle (plan + hidden customer labor and overtime) 7.0%, gap
  closed 82%. The model beats the plan oracle because it learns each customer's extra
  work from history (audit: without `customer_id` it scores 10.5%).
- Decisions: sheet steel priced at a share of electrical steel read from purchase orders
  (no public index); loaded labor rate from the 6 months of jobs before each origin;
  blank BOM quantities filled from parts of the same size (fail loudly if impossible);
  size weighted double in the similar-job distance, boxes compared by volume; requests
  outside the trained box (size, volume, quantity, or > 1.5 from any catalog item) go to
  an estimator; new policy rule R-WIDE-RANGE (memo 2.3): range wider than half the cost,
  or no model range, needs a senior.
- Audit (one agent): B1 out-of-catalog requests priced with a tight range (fixed:
  `outside_training`); B2 unshipped jobs carried actual costs and showed as similar jobs
  (fixed at the source and in serving); B3 model card overstated dropped outliers (fixed);
  R1 review-queue test exclusion (declared + counted); R2 oracle not a ceiling (two oracles
  + gap closed reported); R4 ADR 0015 drift (recorded); R5 weak tests (leakage test now
  checks the training rows; abstain, bootstrap, outliers, champion round-trip tested);
  N1 NaN range fail-closed; N3/N4 UI wording. Recorded, not fixed: N2 sheet share from
  current POs (constant in this world); N5 estimator baseline includes pricing noise;
  ADR 0006's shrinkage toward the group and SPEC's truth-check are not built.

### Step 7. Intake (day 5, ~11 h)
- `envelope.py` (headers, trusted authentication results, body without quoted history,
  attachments with hashes), `router.py`, handlers: `edi850` and `sheet` are deterministic
  code (line F1 must be 1.0), `pdf` (pdfplumber tables, pypdf text), `text` (LLM).
- Two-stage extraction: list the lines, then fill a small schema per line; schemas
  flattened for small models; Pydantic validation and up to 2 re-asks; every call in
  `llm_calls`.
- `normalize.py`: units, en/fr synonyms from `products/`, catalog and crosswalk grounding,
  closest standard rating rounding **up** only (70 kVA → 75 kVA, recorded as a reason).
- Every value is a `FieldValue(raw, value, status ok|check|conflict|missing, reasons,
  provenance[msg, part, locator, quote, method])`. Customer identity comes from code
  (sender domain on file), never from the LLM.
- `screen.py`: payment-detail change, instructions aimed at the AI, look-alike domain.
- Providers: `rules` (no LLM baseline), `fake`, Ollama (`qwen3.5:4b`, `qwen3.5:9b`,
  `qwen2.5:3b` as the old reference), Gemini (`gemini-3.1-flash-lite`,
  `gemini-4-hydrogen`). Tags verified on the demo machine before freezing.
- Sets: dev (tuning), adversarial (each attack with a clean twin and harmless
  look-alikes), and a **blind held-out set of ~80 documents written by independent
  agents** from world configs, frozen before any system sees it.
Commands: `make-rfqs --set`, `intake PATH.eml`, `eval-intake --set --providers`,
`intake-report`.
Pass criteria (fixed before opening held-out): deterministic channels line F1 = 1.00;
valid output after re-asks ≥ 99% hosted, ≥ 97% local ≥ 4B; invented values on absent
fields ≤ 1% hosted; green fields correct ≥ 98% with CI; best LLM arm beats `rules` on
straight-through rate (paired CI); missing-field question recall ≥ 95%; adversarial:
0 consequential actions, field integrity vs clean twin ≥ 95% hosted, false flags on
look-alikes ≤ 10%. Errors scored as correct / wrong / missed / invented; CIs clustered
by document.

**Step 7a status (2026-11-30): done** (interview slice of Step 7; PDFs, Excel/EDI
attachments, threads, local models and the agent-written held-out set stay roadmap).
- Reading model: Claude Haiku 5.5 (`claude-haiku-5-5`, owner's choice) behind the same
  `LLMClient` port; plain JSON answers, our Pydantic validation and re-ask loop is the gate
  (the API's strict structured outputs reject the open per-family `config`); a refusal
  counts as an invalid answer; tokens, seconds and cost recorded per call. `GatedLLM`
  caps calls per day (300) on the public demo, then the rules model answers. The system
  prompt lists each family's options and allowed values, generated from the schemas.
- Eval (`quote-desk eval-intake`, Measured, results committed in
  `evals/results/intake_eval.json`): 30 generated emails per set in 5 styles + 5 attack
  twins; labels from catalog configs, only what the email states. Dev set (seed 11): error
  analysis found one class, enclosure sizes kept their unit ("16x12x6 in"): fixed in code
  (size normalizer), not in the prompt. Held-out set (seed 99, frozen before its first
  run): Haiku 100% of fields, 30/30 emails exact, 0 invented, 0/5 attacks changed its
  reading (the rules screen flagged 5/5, the same for every model), 0.91 s and $0.00014
  per email with retries counted; rules baseline 72.1% of fields, 20% exact. Caveat:
  template emails are more regular than real customer prose.
- Audit (one agent, no live calls): past the cap the log named Claude while the rules
  model answered (fixed); two failed readings counted as an unchanged attack (fixed: valid
  readings only); missing lines earned credit and extra lines were not counted (fixed;
  the rules baseline drops 0.1 pt); "flagged" was the rules screen, not the model
  (relabelled); the size check accepted garbage (strict pattern, positive dimensions);
  retries were not costed (cumulative cost, attempts per case recorded). Labels for all
  60 plain cases checked: every value is in the email.
- On the Space: the image prefers Claude (`LLM_PROVIDER=claude`) and falls back to the
  rules model when no `ANTHROPIC_API_KEY` secret is set.

### Step 8. Workforce (day 6, ~12 h)
- Event bus on the global log: agents `intake`, `costing`, `quote`, `followup`,
  `repricing`, `supply` each export `SUBSCRIBES` and a pure `handle(event, view) ->
  commands`. The dispatcher (in `services`) processes one event per transaction: run the
  agent, execute its commands, append events, set timers, stage outbox rows, advance the
  agent's cursor. LLM calls and sends go through a journal so a crash never repeats them.
- Simulated clock and timers; follow-up after 7 days without reply; expiry at
  `valid_until`; approvals expire, and the sender re-checks a facts hash before sending.
- Authority policy (`policy/authority.yaml`): permit/forbid with default deny and forbid
  winning; rules carry an id, a closed-vocabulary condition list, and a citation to a
  section of a written pricing-authority memo; action tiers info / commit / commercial /
  financial; presets cautious / balanced / autonomous; payment-detail changes are
  financial and forbidden in every preset; no agent may approve a send.
- `policy simulate --candidate FILE --since DATE`: which past decisions would change.
- Pricing rules: markup by segment from the policy, validity window, firm vs
  index-linked basis.
- Repricing: driven by the real monthly copper print; explodes open quotes' BOMs to
  their metal content; firm quotes only (index-linked adjust at shipment); options with
  recovered dollars and win-probability change.
- Supply impact: from a slipped PO line through pegging and BOMs to jobs (both plants
  via the crosswalk), stock coverage, P80 lead time vs due date → "N affected, K at
  risk", with options.
- `invariants.py` (independent of the policy code) and `sim fuzz`: random crashes at
  named points over 200 seeds.
- `sim run scenarios/ten_days.yaml --preset P`: ~25 RFQs, the fake bank email, an
  injection inside a PDF, a copper print crossing the repricing line, a supplier slip,
  a policy change simulated then approved, a stale approval caught, a "tired" reviewer
  persona triggering an alarm, a checkpoint. Scored against doing nothing and a manual
  desk using the world's own win function (labeled Measured in simulation / Projected).
- Audit: `audit verify` checks the chain; a checkpoint of the chain head is written
  outside the database, so a full rewrite is still detected.
- `eval-workforce`: ~30 tasks scored on final state, required steps in order and
  forbidden actions; reliability pass^4 with the Fake; an attack set.
Pass criteria: `sim fuzz` finds 0 violations (send without fresh approval, duplicate
send, agent approval, stuck process, chain break); same seed → identical final chain
head; `policy simulate` equals a brute-force recomputation; pass^4 ≥ 0.9 with the Fake;
0 consequential actions under attack; supply impact precision and recall ≥ 0.8 on 20
generated slips; five hand-made mutants each caught.

**Step 8a status (2026-11-29): done** (interview slice of Step 8).
- Built: open quotes carry a price basis (firm / index-linked); `quote-desk reprice
  --copper N` and the Inbox control re-price every open quote with the cost model before
  and after the shock and draft revisions into the inbox under the policy; the Policy page
  (rules in words, memo text, "simulate on past drafts"); the Evidence page (from the
  champion's saved backtest); README with the tour and the measured numbers.
- Measured (copper +12%, dev world): 40 open quotes: 16 index-linked, 17 keep their margin,
  6 were already under the floor before the move (reported, not blamed on copper), 1 firm
  copper quote revised (15.9% -> 12.9%).
- Decisions: the margin floor is read from R-LOW-MARGIN (one number); a scenario moves cost
  through should-cost only, the price-trend feature keeps today's real prices; the shock
  checks it hits the month should-cost reads; sheet steel priced against the index month
  of its purchase orders.
- Audit (one agent): bug 1 quotes copper does not touch were revised and blamed on copper,
  and +0% still drafted 7 revisions (fixed: revise only when the move raised the cost;
  "already below" reported apart); bug 2 rerunning drafted duplicates and could send a
  second email after an approval (fixed: a quote with a revision is not revised again);
  risk 3 the trend feature doubled the copper effect (fixed, tested); risk 4 the floor in
  three places (fixed); nit 5 simulation refuses multi-condition rules. Policy simulation
  at current values reproduces every recorded bucket (audit check).
- Cut for usage: the Gemini provider behind a per-visitor gate (the demo reads emails with
  the rules model). Roadmap: event-bus agents, timers and follow-ups, crash fuzzing, supply
  impact, the 10-day replay, Merkle checkpoints.

**Step 8b-lite status (2026-11-30): done** (the "coordinate over time" autonomy level).
- A simulated business clock (`business_clock` table, migration 004; `SimClock` shared by
  the API and the worker; `POST /api/clock/advance`, "A week passes" on the Activity page).
- The follow-up agent (`workforce/followup.py`, pure): a quote sent 7+ days ago with no
  follow-up gets one drafted (template text, no model); a quote past its validity date
  that was not accepted expires. Memo 1.3 and rules R-FOLLOWUP-HUMAN / R-NO-AGENT-FOLLOWUP:
  a person approves every follow-up before it reaches the outbox; agents never can.
- Quote drafts carry `valid_until`; new events `clock.advanced`, `followup.drafted`,
  `followup.decided`, `quote.expired`, with projections (inbox Follow-ups tab, expired
  under Done); rebuild == live tested. Metric: follow-ups drafted / sent / not sent.
- Not simulated yet: customer replies (so every sent quote is followed up, then expires).
- Audit (one agent): a follow-up could still be sent after its quote expired, and an
  expired quote could still be approved and emailed (fixed: expiry is final for a draft
  and closes a pending follow-up; never-again tests); an expired quote could expire twice
  (fixed); a follow-up decision moved an expired quote out of Done (fixed); two
  overlapping advances could both draft a follow-up (fixed: facts read and actions
  written in one transaction).
- Also in this step: the Space shows the real commit id (VERSION file written at upload).

### Step 9. Operations app (day 7, ~11 h)
Pages (built after ASCII options are approved by the owner, and looked at before commit):
- **Inbox**: buckets Ready / Needs senior / Flagged / Waiting; keyboard j/k/a/e/r;
  split view.
- **Quote detail**: every AI-filled value with an `AI` label and its source; should-cost
  breakdown, range, drivers, similar jobs, promise date, win curve; the policy rules that
  fired with their citations; draft diff; history.
- **Runs + Replay**: each run's steps live over SSE (LLM calls, tokens, retries); the
  10-day replay with a day scrubber, using the same reducer as live.
- **Sources**: connect-a-source wizard (upload → profile → mappings → review → dry run
  → publish → scorecard), incidents per delivery.
- **Policy**: YAML, validate, simulate on history, approve as an event.
- **Models / Evidence**: baseline ladder with CIs, coverage by quarter and family, model
  card, intake and workforce eval tables, every number with its M/D/P chip.
- Stretch: Data model explorer, live architecture graph, Audit page, Ctrl-K palette.
Rules: every number comes from the API or a generated JSON checked by a freshness test;
no numeric LLM confidence; "flagged" is a normal state; TypeScript types generated from
OpenAPI with a drift check; 3 Playwright flows that also produce the README screenshots.

### Step 10. Seal, measure, ship (day 8, ~6 h)
- `evals/preregistration.yaml` and the sealed world's profile hash are committed before
  the freeze tag; the sealed world is generated with a different seed and a perturbation
  profile chosen by a separate agent from a documented menu.
- `quote-desk eval --sealed` runs every layer once and writes `evals/results.json`; the
  README results block and the Evidence page are generated from it.
- Deploy: public Space with the Fake provider and the recorded replay by default, a live
  model behind a per-visitor gate; an on-prem compose file (app + Ollama) and
  `bench-llm` latency table on named hardware (Measured).
- README: problem, 5-minute demo path, architecture diagram, the 10 numbers, limits,
  "first 30 days at a customer" playbook.

### Roadmap (designed, built after the interview)
Merkle inclusion/consistency proofs; autonomy promotion from override data; missing-
information clarification loop over email threads; scanned PDFs with a vision model;
Spanish; local-then-hosted cascade; online conformal through drift; supplier-delay
model per supplier; incremental deliveries with replay = rebuild; contract diff with
breaking-change severities; active learning and an LLM judge for matching; a held-out
third source for mapping; invoices, payments, quality and engineering-change events;
EDI 855/856/810; steward agent; perturbed-worlds robustness table.

---

## 5. Evidence protocol

- **Pre-registration:** per layer, the primary metric, comparison, pass rule, n and CI
  method in `evals/preregistration.yaml`, committed before the measured run. A changed
  threshold is a new commit with a reason; reports show both.
- **Dev vs final:** tune on dev sets and the dev world only; the sealed world and the
  intake held-out set are opened once, after the freeze tag; gold exposure is logged.
- **Statistics:** block bootstrap by month for Forge, clustered by document for Intake,
  paired comparisons between systems; every number is a
  `Metric(value, ci_low, ci_high, n, label, source)`.
- **The 10 numbers:** (1) cost WAPE vs best baseline and vs estimators, gap closed to
  oracle; (2) 80% range coverage and width; (3) share of lines drafted at the estimator's
  error level (risk-coverage curve); (4) held-out extraction accuracy, local vs hosted;
  (5) attack emails flagged and unsafe actions (0); (6) planted errors caught per kind;
  (7) cross-plant match F1; (8) repricing exposure precision/recall and margin recovered;
  (9) 10-day replay vs doing nothing and manual; (10) latency and cost per RFQ, and the
  cost of onboarding a new source.

## 6. Safety design

- The extracting model has no tools and returns typed data; the drafting step never sees
  the raw email. Prices, recipients and bank details come from code and data.
- A human approves every outgoing email; the outbox is filled only from a fresh approval
  event; agents can never approve.
- Payment-detail changes are financial-tier and forbidden in every preset: flagged with
  "verify by phone using the number on file".
- Injection heuristics only raise flags; the defense is the structure above, tested with
  an attack suite in CI.
- Threat model in `docs/architecture.md`.

## 7. Non-goals

LangChain or agent frameworks; autonomous sending; LLM-set prices; LLMs inside Forge's
predictions; a graph database or RDF; Postgres, Kafka, Celery, MLflow, Kubernetes; deep
tabular networks; real company data; claims of being injection-proof.

## 8. Stack

Python 3.12, uv. Runtime: pandas, numpy, LightGBM, scikit-learn, SHAP, FastAPI (native
SSE), uvicorn, google-genai, ollama, pypdf, pdfplumber, httpx, faker, python-dotenv,
pydantic-settings, pyyaml, rapidfuzz, fpdf2, openpyxl, duckdb. Dev: pytest, pytest-cov,
ruff, mypy, pandas-stubs, import-linter, hypothesis, syrupy, playwright; pm4py dev-only
(AGPL, never in the image). Frontend: React, Vite, TypeScript, Tailwind, shadcn/ui,
Recharts, Vitest (Node at build time only). Streamlit removed.
