// The cost model's evidence, read from the champion's saved backtest (/api/model): every
// number here is computed by the code (Measured, synthetic dev world), none typed by hand.

import { useEffect, useState } from 'react'
import { getModel } from '@/lib/api'
import type { ModelInfo } from '@/lib/types'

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
  useEffect(() => {
    getModel().then(setM)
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
