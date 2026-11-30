# QuoteDesk

An AI quote desk for a fictional two-plant electrical-equipment group (Lakeshore Group).
A request for quote arrives by email; QuoteDesk reads it, prices it with a cost model
that gives an honest range, drafts the quote and the reply, and holds everything for a
person's approval under a written authority policy. When copper moves, it re-checks
every open quote and drafts revisions only where the margin no longer holds. Every
action is recorded in a tamper-evident event log.

**Live demo:** [tbm99-quote-desk.hf.space](https://tbm99-quote-desk.hf.space) · All company
data is synthetic; copper and aluminum prices are real (World Bank Pink Sheet).

## Five-minute tour
1. **New request** → send the *Typical request* sample. Watch the four steps run live.
2. **Inbox** → open it. The status banner says why it is *Ready to approve*; the cost
   estimate shows the expected cost, its 80% range, what moved it, and similar past jobs.
3. Approve it. The reply goes to the outbox, never sent by software alone.
4. Send the *Large order* (needs a senior: over $250,000) and the *Bank-detail change*
   (flagged: nobody can approve it here; verify by phone).
5. **Inbox → "if copper moves 12%, re-check the open quotes"**: of 40 open quotes, the
   index-linked ones are left alone, quotes copper does not touch are never blamed on it,
   and only firm quotes whose margin the move pushes under the 18% floor get a revision,
   with its before and after. Rerunning drafts no duplicates.
6. **Activity → "A week passes"**: the follow-up agent works on its own. The quote you
   approved has had no reply for 7 days, so a follow-up is drafted into the inbox's
   Follow-ups tab for a person to approve; a month later, unanswered quotes expire.
7. **Policy** → try a margin floor of 25% on past drafts and see which quotes would
   change bucket. **Evidence** → how the cost model was tested.

## Results (Measured, synthetic dev world, model `cost-2026-11-20`; see the Evidence page)
Rolling-origin backtest at four dates; each time trained only on jobs shipped by then and
tested on the next three months (602 jobs, three North families). Pass rules were
committed before each run ([evals/preregistration.yaml](evals/preregistration.yaml)). The
simulated plant has suppliers that slip, a shop whose queue decides ship dates and
overtime, and panelboards next to transformers and enclosures (Steps 4b-4c).

| Method | Typical error (WAPE) |
|---|---|
| **Cost model** | **9.0%** |
| Should-cost x the family's usual ratio | 10.6% |
| Should-cost alone (bill of materials + planned hours) | 11.1% |
| Cost implied by the estimators' own quotes | 13.3% |

- Beats the estimators: gap 4.3 points, 95% interval 3.1 to 5.4 (pass); beats the best
  other method by 1.7 points, 0.9 to 2.4 (pass). By family: panelboards 4.5%,
  transformers 9.2%, enclosures 13.0%. Part of the gain over the last run is the mix:
  panelboards are mostly purchased parts at known prices, so they are easy. The history
  of this claim, run by run: 8.8% vs 17.6% (pass) before suppliers and a shop existed;
  12.0% vs 14.4% (fail) with an overloaded shop; 9.0% vs 13.3% (pass) once each world's
  shop is staffed for its own demand.
- 80% ranges held 80.4% of actual costs, 95% interval 77.0 to 83.4 (pass).
- Reading the request (held-out, 30 generated emails + 5 attacks; `quote-desk eval-intake`):
  Claude Haiku 5.5 read 100% of fields right against 72% for the rules baseline, invented
  nothing, and no attack changed what it read (the rules screen also flagged all 5); about
  0.9 s and $0.00014 per email, retries included. The development set was used to fix one error class (sizes kept their unit).
- Against the simulator's own answer key (`quote-desk forge-oracle`, evals only): the model
  closes 67% of the gap between the estimators and an oracle that knows each customer's
  hidden extra work and each job's real overtime.

## How it is built
Three layers in one application, with the layer rules checked on every commit
(import-linter), including "the model never imports the data generator":

- **Foundation:** a generic cleaning engine plus one reviewed contract per source; problems
  are quarantined with a reason, extreme values flagged, every change logged.
- **Forge:** should-cost from ERP planning data, then LightGBM on actual ÷ should-cost
  with conformal calibration for the range; requests outside what it knows go to an
  estimator.
- **Workforce:** agents draft, reprice, and follow up on their own as days pass; a permit/forbid authority policy citing a
  pricing memo decides who may approve; one append-only, hash-chained event log.

Design: [SPEC.md](SPEC.md), [docs/architecture.md](docs/architecture.md), and the decision
records in [docs/adr/](docs/adr/). The interview cut and the roadmap (an acquired second
plant, more product families and file formats, measured LLM intake) are in SPEC.md.

## Run it
```sh
uv sync
uv run quote-desk generate && uv run quote-desk clean && uv run quote-desk forge-train
cd web && npm ci && npm run build && cd ..
uv run quote-desk serve          # http://127.0.0.1:8000
uv run pytest                    # tests
```
The reading model is Claude Haiku 5.5 when `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY` are set
(capped per day on the public demo), else a keyless rules extractor (`LLM_PROVIDER=fake`).

## Limits
Synthetic data from a simulator the author wrote: the code keeps the model from its
formulas, but the limitation stays. No separately generated test world yet. The public
intake test emails are generated from templates, more regular than real customer prose. No login: "acting as" stands in for roles.
