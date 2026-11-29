// The authority policy as people read it: each rule, what it allows or forbids, and the
// memo section it implements. Rules with a threshold can be tried with another value on
// every quote already drafted, before anyone changes the real policy.

import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { getPolicy, simulatePolicy } from '@/lib/api'
import type { PolicyRule, Simulation } from '@/lib/types'
import { cn } from '@/lib/utils'
import { BUCKET_INFO } from '@/lib/words'

const FIELD: Record<string, string> = {
  margin: 'margin',
  total: 'quote value ($)',
  flag_count: 'warnings',
  range_width: 'cost range width (share of the cost)',
}

function who(rule: PolicyRule): string {
  const p = rule.principal
  if (p.kind === 'agent') return 'software agents'
  if (p.roles_in) return p.roles_in.join(' and ') + 's'
  if (p.roles_not_in) return `anyone but a ${p.roles_not_in.join(' or ')}`
  return 'everyone'
}

function Simulate({ rule }: { rule: PolicyRule }) {
  const [value, setValue] = useState(String(rule.when[0].value))
  const [result, setResult] = useState<Simulation | null>(null)
  const [error, setError] = useState('')
  const run = async () => {
    setError('')
    try {
      setResult(await simulatePolicy(rule.id, Number(value)))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <div className="mt-2 rounded-md bg-muted/40 p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span>Try {FIELD[rule.when[0].field] ?? rule.when[0].field} {rule.when[0].op}</span>
        <input className="w-28 rounded border bg-background px-2 py-0.5" value={value} onChange={(e) => setValue(e.target.value)} />
        <Button size="xs" variant="outline" onClick={run}>
          Simulate on past drafts
        </Button>
        {error && <span className="text-destructive">{error}</span>}
      </div>
      {result && (
        <div className="mt-2">
          {result.changes.length === 0 ? (
            <p>No change on any of the {result.checked} drafted quotes.</p>
          ) : (
            <>
              <p>
                {result.changes.length} of {result.checked} drafted quotes would land in a different bucket:
              </p>
              <ul className="mt-1 list-disc pl-5">
                {result.changes.map((c) => (
                  <li key={c.quote_id}>
                    {c.quote_id} ({c.customer}): {BUCKET_INFO[c.from as keyof typeof BUCKET_INFO]?.label ?? c.from} →{' '}
                    {BUCKET_INFO[c.to as keyof typeof BUCKET_INFO]?.label ?? c.to}
                  </li>
                ))}
              </ul>
            </>
          )}
          <p className="mt-1 text-muted-foreground">A preview only: the real policy and the log are unchanged.</p>
        </div>
      )}
    </div>
  )
}

export function PolicyPage() {
  const [policy, setPolicy] = useState<{ version: string; rules: PolicyRule[] } | null>(null)
  useEffect(() => {
    getPolicy().then(setPolicy)
  }, [])
  return (
    <div className="mx-auto max-w-4xl space-y-6 px-4 py-6">
      <div>
        <h1 className="text-xl font-semibold">Authority policy {policy?.version}</h1>
        <p className="text-sm text-muted-foreground">
          Who may approve sending a quote. An action is allowed only if a rule permits it and no rule forbids it; a
          forbid always wins. Every rule implements a section of the Pricing Authority Memo, and every decision in the
          inbox names the rule that made it.
        </p>
      </div>
      <div className="space-y-3">
        {policy?.rules.map((rule) => (
          <div key={rule.id} className="rounded-lg border p-3">
            <div className="flex flex-wrap items-baseline gap-2">
              <span
                className={cn(
                  'rounded px-1.5 text-xs font-medium',
                  rule.effect === 'permit' ? 'bg-emerald-50 text-emerald-800' : 'bg-rose-50 text-rose-800',
                )}
              >
                {rule.effect}
              </span>
              <span className="font-mono text-xs text-muted-foreground">{rule.id}</span>
              <span className="text-sm font-medium">
                {rule.effect === 'permit' ? 'Allows' : 'Stops'} {who(rule)}
              </span>
            </div>
            <p className="mt-1 text-sm">
              {rule.reason}
              {rule.when.length > 0 && (
                <span className="text-muted-foreground">
                  {' '}
                  (when {rule.when.map((c) => `${FIELD[c.field] ?? c.field} ${c.op} ${c.value}`).join(' and ')})
                </span>
              )}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              Memo {rule.source}: {rule.memo}
            </p>
            {rule.when.length > 0 && <Simulate rule={rule} />}
          </div>
        ))}
      </div>
    </div>
  )
}
