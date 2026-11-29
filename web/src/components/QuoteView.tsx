// One quote, read top to bottom: status and why → the decision → what was asked →
// the price and how it was estimated → the reply → the history. Each section answers one
// question an estimator has (research v2-06: Ramp rationale, Paperless "found in", HAX G11/G16).

import { ChevronDown, ChevronRight } from 'lucide-react'
import { useState } from 'react'
import { CostEstimate, TrackRecord, useModelInfo } from '@/components/CostEstimate'
import { Button } from '@/components/ui/button'
import { ApiError, decide, decideFollowup } from '@/lib/api'
import type { Quote, QuoteLine } from '@/lib/types'
import { cn } from '@/lib/utils'
import { BUCKET_INFO, OPTION_LABEL, TONE, familyName, money } from '@/lib/words'

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <div>
        <h3 className="text-sm font-semibold">{title}</h3>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      {children}
    </section>
  )
}

function StatusBanner({ quote }: { quote: Quote }) {
  const policy = quote.policy
  if (!policy) return null
  const state = quote.expired ? 'expired' : quote.followup?.status === 'pending' ? 'followup' : (quote.decision ?? policy.bucket)
  const info = BUCKET_INFO[state]
  const why = [...policy.flags, ...policy.reasons]
  return (
    <div className={cn('rounded-lg border p-3', TONE[info.tone])}>
      <div className="font-semibold">{info.label}</div>
      <p className="text-sm">{info.explain}</p>
      {why.length > 0 && (
        <ul className="mt-2 list-disc space-y-0.5 pl-5 text-sm">
          {why.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-xs opacity-75">
        Decided by authority policy {policy.policy_version}
        {policy.rule_ids.length > 0 && <> · rule {policy.rule_ids.join(', ')}</>} · source: Pricing Authority Memo
      </p>
    </div>
  )
}

function DecisionBar({ quote, onDecided }: { quote: Quote; onDecided: () => void }) {
  const [role, setRole] = useState<'estimator' | 'senior'>('estimator')
  const [error, setError] = useState('')
  const bucket = quote.policy?.bucket
  if (quote.decision || (bucket !== 'ready' && bucket !== 'needs_senior')) return null
  const blocked = bucket === 'needs_senior' && role === 'estimator'
  const act = async (decision: 'approved' | 'rejected') => {
    setError('')
    try {
      await decide(quote.quote_id, decision, role, quote.version)
      onDecided()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }
  return (
    <div className="rounded-lg border bg-muted/40 p-3">
      <div className="flex flex-wrap items-center gap-3">
        <label className="text-sm">
          Acting as{' '}
          <select
            className="rounded-md border bg-background px-2 py-1 text-sm"
            value={role}
            onChange={(e) => setRole(e.target.value as 'estimator' | 'senior')}
          >
            <option value="estimator">Estimator</option>
            <option value="senior">Senior estimator</option>
          </select>
        </label>
        <Button onClick={() => act('approved')} disabled={blocked}>
          Approve and queue reply
        </Button>
        <Button variant="outline" onClick={() => act('rejected')}>
          Reject
        </Button>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        {blocked
          ? 'An estimator cannot approve this one: switch to Senior estimator, or reject it.'
          : `Approving puts the reply below in the outbox for ${quote.recipient}. Software never approves or sends on its own.`}
      </p>
      {error && <p className="mt-1 text-sm text-destructive">{error}</p>}
    </div>
  )
}

function FollowupBar({ quote, onDecided }: { quote: Quote; onDecided: () => void }) {
  const [role, setRole] = useState<'estimator' | 'senior'>('estimator')
  const [error, setError] = useState('')
  if (quote.followup?.status !== 'pending') return null
  const act = async (decision: 'approved' | 'rejected') => {
    setError('')
    try {
      await decideFollowup(quote.quote_id, decision, role)
      onDecided()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }
  return (
    <div className="space-y-2 rounded-lg border border-blue-200 bg-blue-50/50 p-3">
      <div className="text-sm font-semibold">Follow-up drafted by the follow-up agent</div>
      <p className="text-xs text-muted-foreground">Why now: {quote.followup.reason}</p>
      <pre className="whitespace-pre-wrap rounded-md border bg-background p-2 font-sans text-sm">{quote.followup.body}</pre>
      <div className="flex flex-wrap items-center gap-3">
        <select
          className="rounded-md border bg-background px-2 py-1 text-sm"
          value={role}
          onChange={(e) => setRole(e.target.value as 'estimator' | 'senior')}
          aria-label="Acting as"
        >
          <option value="estimator">Estimator</option>
          <option value="senior">Senior estimator</option>
        </select>
        <Button onClick={() => act('approved')}>Approve and queue follow-up</Button>
        <Button variant="outline" onClick={() => act('rejected')}>Do not send</Button>
        {error && <span className="text-sm text-destructive">{error}</span>}
      </div>
    </div>
  )
}

function Options({ line }: { line: QuoteLine }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {Object.entries(line.config).map(([key, value]) => (
        <span
          key={key}
          className={cn(
            'rounded-md border px-2 py-0.5 text-xs',
            value === null && 'border-dashed border-amber-300 bg-amber-50 text-amber-800',
          )}
        >
          <span className="text-muted-foreground">{OPTION_LABEL[key] ?? key}:</span>{' '}
          {value === null ? 'not stated' : String(value)}
        </span>
      ))}
    </div>
  )
}

function Estimate({ line }: { line: QuoteLine }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="text-xs">
      <button className="flex items-center gap-1 text-primary" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
        Similar past jobs
      </button>
      {open && (
        <div className="mt-2 space-y-2 rounded-md border p-2">
          <p className="text-muted-foreground">
            The closest jobs in the history, with their material cost moved to today’s metal price: a check an
            estimator can do by eye.
          </p>
          <table className="w-full">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="font-normal">Similar past job</th>
                <th className="font-normal">Quoted</th>
                <th className="text-right font-normal">Cost then</th>
                <th className="text-right font-normal">Same job today</th>
              </tr>
            </thead>
            <tbody>
              {line.similar.map((job, i) => (
                <tr key={job.job_id} className={cn('border-t', i === 0 && 'font-medium')}>
                  <td className="py-1">
                    {job.description}
                    {i === 0 && <span className="ml-1 text-primary">(closest)</span>}
                  </td>
                  <td>{job.quote_date.slice(0, 7)}</td>
                  <td className="text-right tabular-nums">{money(job.actual_unit_cost)}</td>
                  <td className="text-right tabular-nums">{money(job.adjusted_unit_cost)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export function QuoteView({ quote, onDecided }: { quote: Quote; onDecided: () => void }) {
  const model = useModelInfo()
  const cost = quote.lines.reduce((sum, l) => sum + l.qty * l.unit_cost, 0)
  const margin = quote.total ? (quote.total - cost) / quote.total : 0
  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="text-xl font-semibold">{quote.customer}</h2>
          <p className="text-sm text-muted-foreground">
            Quote {quote.quote_id} · reply goes to {quote.recipient || 'no contact on file'}
          </p>
        </div>
        <div className="text-right">
          <div className="text-2xl font-semibold tabular-nums">{money(quote.total)}</div>
          <div className="text-xs text-muted-foreground">margin {(margin * 100).toFixed(1)}% · internal</div>
        </div>
      </header>

      {quote.revision && (
        <div className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900">
          <div className="font-semibold">Revision of open quote {quote.revision.quote_id}</div>
          <p>
            Quoted at {money(quote.revision.unit_price, true)} a unit. The expected cost moved from{' '}
            {money(quote.revision.cost_before)} to {money(quote.revision.cost_after)}: {quote.revision.reason}. The
            revised price below restores the target margin; the customer only hears of it if a person approves.
          </p>
        </div>
      )}
      <StatusBanner quote={quote} />
      <DecisionBar quote={quote} onDecided={onDecided} />
      <FollowupBar quote={quote} onDecided={onDecided} />

      <Section title="What the customer asked for" hint="Read from the email. Dashed options were not stated: the reply asks for them.">
        <div className="space-y-3">
          {quote.lines.map((line, i) => (
            <div key={i} className="space-y-1.5 rounded-lg border p-3">
              <div className="text-sm font-medium">
                {line.qty} × {familyName(line.family)}
              </div>
              <Options line={line} />
            </div>
          ))}
        </div>
      </Section>

      <Section
        title="Cost estimate"
        hint="The expected cost per unit and the range it will most likely fall in (80% of past actual costs did)."
      >
        <div className="space-y-3">
          {quote.lines.map((line, i) => (
            <CostEstimate key={i} line={line} />
          ))}
          <TrackRecord info={model} />
        </div>
      </Section>

      <Section title="Price" hint="Unit price = expected cost ÷ (1 − target margin for this customer's segment).">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted-foreground">
            <tr>
              <th className="font-normal">Line</th>
              <th className="text-right font-normal">Qty</th>
              <th className="text-right font-normal">Expected unit cost</th>
              <th className="text-right font-normal">Unit price</th>
              <th className="text-right font-normal">Line total</th>
            </tr>
          </thead>
          <tbody>
            {quote.lines.map((line, i) => (
              <tr key={i} className="border-t align-top">
                <td className="py-2 pr-2">
                  {familyName(line.family)}
                  <Estimate line={line} />
                </td>
                <td className="py-2 text-right tabular-nums">{line.qty}</td>
                <td className="py-2 text-right tabular-nums">{money(line.unit_cost, true)}</td>
                <td className="py-2 text-right tabular-nums">{money(line.unit_price, true)}</td>
                <td className="py-2 text-right font-medium tabular-nums">{money(line.qty * line.unit_price, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>

      <Section
        title="Reply to the customer"
        hint="Built from a template and the approved figures only. The drafting step never sees the raw email, and costs and margins never appear."
      >
        <pre className="whitespace-pre-wrap rounded-lg border bg-muted/40 p-3 font-sans text-sm">{quote.reply}</pre>
      </Section>

      <Section title="History" hint="Every step is an entry in the tamper-evident event log.">
        <ol className="space-y-1 border-l pl-4 text-sm">
          {quote.history.map((h) => (
            <li key={h.position}>
              <span className="text-muted-foreground tabular-nums">{new Date(h.at).toLocaleTimeString()}</span> {h.text}
            </li>
          ))}
        </ol>
      </Section>
    </div>
  )
}
