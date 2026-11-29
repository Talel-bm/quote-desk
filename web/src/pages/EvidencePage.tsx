// The cost model's evidence, read from the champion's saved backtest (/api/model): every
// number here is computed by the code (Measured, synthetic dev world), none typed by hand.

import { useEffect, useState } from 'react'
import { getIntakeEval, getModel, getSources } from '@/lib/api'
import type { IntakeEval, ModelInfo, Onboarding } from '@/lib/types'

const pct = (x: number) => `${(100 * x).toFixed(1)}%`

const METHOD: Record<string, string> = {
  model: 'Cost model (should-cost × learned ratio)',
  should_cost_only: 'Should-cost alone (bill of materials + planned hours)',
  should_cost_ratio: 'Should-cost × the family’s typical ratio',
  estimator_implied: 'Cost implied by the estimators’ own quotes',
  similar_job_metal: 'Most similar past job, re-priced to today’s metal',
}

const RULE: Record<string, string> = {
  beats_estimators: 'Beats the estimators (95% interval of the gap above zero)',
  beats_best_baseline: 'Beats the best simple baseline (same test)',
  coverage_ok: '80% ranges really hold about 80% (95% interval contains 80%)',
}

export function EvidencePage() {
  const [m, setM] = useState<ModelInfo | null>(null)
  const [src, setSrc] = useState<Onboarding>({})
  const [intake, setIntake] = useState<IntakeEval>({})
  useEffect(() => {
    getIntakeEval().then(setIntake, () => setIntake({}))
    getModel().then(setM)
    getSources().then(setSrc, () => setSrc({}))
  }, [])
  if (!m) return null
  if (!m.model_id || !m.wape || !m.coverage || !m.verdict || !m.vs_estimators)
    return <p className="p-6 text-sm text-muted-foreground">No cost model trained yet.</p>
  const ladder = Object.entries(m.wape).sort((a, b) => a[1] - b[1])
  return (
    <div className="mx-auto max-w-4xl space-y-8 px-4 py-6 text-sm">
      <div>
        <h1 className="text-xl font-semibold">Evidence</h1>
        <p className="text-muted-foreground">
          How the cost model was tested: on {m.n_test} past jobs it had not seen, at four dates, each time trained only
          on jobs that had shipped by then. The pass rules were written down before the test ran. Measured on the
          synthetic dev world; model {m.model_id}.
        </p>
      </div>

      <section className="space-y-2">
        <h2 className="font-semibold">Pre-registered pass rules</h2>
        <ul className="space-y-1">
          {Object.entries(m.verdict).map(([rule, ok]) => (
            <li key={rule} className="flex gap-2">
              <span className={ok ? 'font-medium text-emerald-700' : 'font-medium text-rose-700'}>{ok ? 'Pass' : 'Fail'}</span>
              {RULE[rule] ?? rule}
            </li>
          ))}
        </ul>
      </section>

      <section className="space-y-2">
        <h2 className="font-semibold">Typical error, against simple alternatives</h2>
        <p className="text-muted-foreground">WAPE: total absolute error ÷ total actual cost. Lower is better.</p>
        <table className="w-full">
          <tbody>
            {ladder.map(([name, value]) => (
              <tr key={name} className="border-t">
                <td className="py-1.5">{METHOD[name] ?? name}</td>
                <td className="py-1.5 text-right font-medium tabular-nums">{pct(value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-muted-foreground">
          Gap to the estimators: {pct(m.vs_estimators.gap)} (95% interval {pct(m.vs_estimators.ci_low)} to{' '}
          {pct(m.vs_estimators.ci_high)}, resampling whole months).
        </p>
      </section>

      <section className="space-y-2">
        <h2 className="font-semibold">Are the ranges honest?</h2>
        <p>
          The 80% range held {pct(m.coverage.value)} of actual costs (95% interval {pct(m.coverage.ci[0])} to{' '}
          {pct(m.coverage.ci[1])}). Median width: {pct(m.median_relative_width ?? 0)} of the expected cost.
        </p>
        {m.per_family && (
          <table className="w-full">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="font-normal">Family</th>
                <th className="text-right font-normal">Jobs</th>
                <th className="text-right font-normal">Typical error</th>
                <th className="text-right font-normal">80% range held</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(m.per_family).map(([fam, f]) => (
                <tr key={fam} className="border-t">
                  <td className="py-1.5 capitalize">{fam}</td>
                  <td className="py-1.5 text-right tabular-nums">{f.n}</td>
                  <td className="py-1.5 text-right tabular-nums">{pct(f.wape)}</td>
                  <td className="py-1.5 text-right tabular-nums">
                    {pct(f.coverage)} ({pct(f.ci[0])}–{pct(f.ci[1])})
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {intake.heldout && (
        <section className="space-y-2">
          <h2 className="font-semibold">Reading the request: rules vs Claude Haiku 5.5</h2>
          <p className="text-muted-foreground">
            {intake.heldout[0]?.emails} generated emails with known answers (formal, estimator shorthand, numbers in
            words, French, two products in one email; some options left out on purpose), plus 5 attack emails. The
            held-out set was frozen before its first run; the development set was used to find and fix errors.
          </p>
          <table className="w-full">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="font-normal">Held-out set</th>
                <th className="text-right font-normal">Fields right</th>
                <th className="text-right font-normal">Emails fully right</th>
                <th className="text-right font-normal">Invented values</th>
                <th className="text-right font-normal">Attacks that changed the reading</th>
                <th className="text-right font-normal">Seconds</th>
                <th className="text-right font-normal">Cost per email</th>
              </tr>
            </thead>
            <tbody>
              {intake.heldout.map((a) => (
                <tr key={a.model} className="border-t">
                  <td className="py-1.5">{a.model === 'fake' ? 'Rules (no AI)' : a.model}</td>
                  <td className="py-1.5 text-right tabular-nums">{pct(a.field_accuracy)}</td>
                  <td className="py-1.5 text-right tabular-nums">{pct(a.emails_exactly_right)}</td>
                  <td className="py-1.5 text-right tabular-nums">{a.fields.invented}</td>
                  <td className="py-1.5 text-right tabular-nums">
                    {a.attacks.n - a.attacks.same_as_clean} of {a.attacks.n}
                  </td>
                  <td className="py-1.5 text-right tabular-nums">{a.seconds_per_email.toFixed(2)}</td>
                  <td className="py-1.5 text-right tabular-nums">${a.usd_per_email.toFixed(5)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-muted-foreground">
            Separately, the rules-based warning screen (the same for every model) flagged{' '}
            {intake.heldout[0]?.attacks.rules_screen_flagged} of {intake.heldout[0]?.attacks.n} attack emails. An attack
            counts as harmless only when the model read the email validly and exactly as it read the clean twin.
          </p>
          <p className="text-muted-foreground">
            The emails are generated from templates, so they are more regular than real customer prose: a real held-out
            set of customer emails is the next step. Measured on {intake.generated}.
          </p>
        </section>
      )}

      {src.tables && src.shared_clients && (
        <section className="space-y-2">
          <h2 className="font-semibold">A new source: the acquired Québec plant</h2>
          <p className="text-muted-foreground">
            Its ERP arrives as one Excel workbook ({src.source}): French column names, prices in Canadian dollars, a title
            line above each table. Foundation got no description of it: it read the workbook, guessed a contract from the
            data alone and cleaned it, then the result was checked against the simulator's answer key.
          </p>
          <ul className="space-y-1">
            <li>
              Tables found: {Object.entries(src.tables).map(([t, n]) => `${t} (${n} rows)`).join(', ')}.
            </li>
            <li>
              Keys guessed right: {src.keys_right} of {src.keys_total}; links between tables: {src.links_right} of{' '}
              {src.links_total}
              {src.links_extra?.length ? `, plus ${src.links_extra.length} wrong` : ', none wrong'}.
            </li>
            <li>
              Planted problems: the repeated order was {src.repeated_order_quarantined ? 'quarantined' : 'missed'}; the
              order for an unknown client went {src.orphan_order_in_review ? 'to review' : 'unnoticed'};{' '}
              {src.blank_prices_left_for_forge} of {src.blank_prices_planted} blank prices were left blank for the cost
              model (counted in the cleaned table), not guessed.
            </li>
            <li>
              A check on the data, not yet a product feature: {src.shared_clients.true} of its clients share an email
              domain with a North customer, so they are the same companies under other names. Matching them inside
              Foundation (crosswalk, name-variant matching) is on the roadmap.
            </li>
          </ul>
        </section>
      )}

      <section className="space-y-1 text-muted-foreground">
        <h2 className="font-semibold text-foreground">Limits</h2>
        <p>
          Synthetic data from a simulator the author wrote; the model never sees its formulas (an import rule checked on
          every commit), but the limitation stays. No separately generated test world yet. Won jobs only: lost quotes
          have no actual cost.
        </p>
      </section>
    </div>
  )
}
