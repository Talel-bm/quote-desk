// One line's cost estimate: the expected cost and its 80% range on a bar, what moved the
// estimate, the should-cost it started from, and the model's track record. Numbers come
// from the API; the track record is the model's own backtest (Measured, dev world).

import { useEffect, useState } from 'react'
import { getModel } from '@/lib/api'
import type { ModelInfo, QuoteLine } from '@/lib/types'
import { familyName, money } from '@/lib/words'

const pct = (x: number) => `${(100 * x).toFixed(1)}%`

/** Where a value sits on the bar, in percent of its width. */
export function position(value: number, lo: number, hi: number): number {
  if (hi <= lo) return 50
  return Math.min(100, Math.max(0, ((value - lo) / (hi - lo)) * 100))
}

function RangeBar({ p10, p50, p90 }: { p10: number; p50: number; p90: number }) {
  const lo = p10 * 0.9
  const hi = p90 * 1.1
  return (
    <div className="space-y-1">
      <div className="relative h-2 rounded-full bg-muted">
        <div
          className="absolute h-2 rounded-full bg-primary/30"
          style={{ left: `${position(p10, lo, hi)}%`, right: `${100 - position(p90, lo, hi)}%` }}
        />
        <div className="absolute -top-1 h-4 w-0.5 bg-primary" style={{ left: `${position(p50, lo, hi)}%` }} />
      </div>
      <div className="flex justify-between text-xs text-muted-foreground tabular-nums">
        <span>low {money(p10)}</span>
        <span className="font-medium text-foreground">expected {money(p50)}</span>
        <span>high {money(p90)}</span>
      </div>
    </div>
  )
}

export function useModelInfo(): ModelInfo | null {
  const [info, setInfo] = useState<ModelInfo | null>(null)
  useEffect(() => {
    getModel().then(setInfo, () => setInfo(null))
  }, [])
  return info
}

export function TrackRecord({ info }: { info: ModelInfo | null }) {
  if (!info?.model_id || !info.coverage || !info.wape || !info.vs_estimators) return null
  return (
    <p className="text-xs text-muted-foreground">
      Track record (measured on {info.n_test} past jobs it had not seen, synthetic dev world): 80% ranges held{' '}
      {pct(info.coverage.value)} of actual costs; typical error {pct(info.wape.model)} against{' '}
      {pct(info.wape.estimator_implied)} for the cost implied by the estimators’ quotes. Model {info.model_id}.
    </p>
  )
}

export function CostEstimate({ line }: { line: QuoteLine }) {
  const ranged = line.p10 !== null && line.p90 !== null && !line.needs_estimator
  const sc = line.should_cost
  return (
    <div className="space-y-3 rounded-lg border p-3">
      <div className="flex items-baseline justify-between gap-2">
        <div className="text-sm font-medium">
          {line.qty} × {familyName(line.family)}
        </div>
        <div className="text-xs text-muted-foreground">per unit</div>
      </div>
      {ranged ? (
        <RangeBar p10={line.p10!} p50={line.unit_cost} p90={line.p90!} />
      ) : (
        <div className="rounded-md border border-amber-200 bg-amber-50 p-2 text-sm text-amber-900">
          Estimated from a single similar past job ({money(line.unit_cost)}), with no range.
          {line.needs_estimator && <> The model was not used: {line.needs_estimator}.</>} An estimator should check it.
        </div>
      )}
      {ranged && (
        <div className="grid gap-3 text-xs sm:grid-cols-2">
          <div>
            <div className="mb-1 font-medium">Started from the should-cost</div>
            <div className="text-muted-foreground">
              Materials {money(sc.material ?? 0)} (bill of materials at last month’s metal prices) + labor{' '}
              {money(sc.labor ?? 0)} (routing hours) = {money(sc.total ?? 0)}
            </div>
            {line.catalog_item && <div className="mt-1 text-muted-foreground">Catalog item: {line.catalog_item}</div>}
          </div>
          <div>
            <div className="mb-1 font-medium">What moved it, compared with a typical job</div>
            <div className="flex flex-wrap gap-1">
              {line.drivers.map(([name, factor]) => (
                <span
                  key={name}
                  className={
                    'rounded border px-1.5 py-0.5 tabular-nums ' +
                    (factor > 1 ? 'border-rose-200 text-rose-800' : 'border-emerald-200 text-emerald-800')
                  }
                >
                  {name} ×{factor.toFixed(2)}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
