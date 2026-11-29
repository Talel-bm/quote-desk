// What the agents did: every request handled, step by step, with timings, plus the
// integrity check of the event log (research v2-06: Temporal's compact run history).

import { CheckCircle2, ShieldAlert } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { advanceClock, getClock, getRuns } from '@/lib/api'
import { useLog } from '@/lib/live'
import type { Run } from '@/lib/types'
import { cn } from '@/lib/utils'
import { STEP_LABEL, ago } from '@/lib/words'

const STATUS: Record<string, string> = {
  running: 'Working…',
  inbox: 'Draft in the inbox',
  flagged: 'Flagged in the inbox',
  failed: 'Could not be read',
}

export function ActivityPage() {
  const [runs, setRuns] = useState<Run[]>([])
  const [audit, setAudit] = useState<{ events: number; intact: boolean; first_bad_position: number | null } | null>(null)
  const [clock, setClock] = useState<{ business_date: string; followups: { drafted: number; sent: number; rejected: number } } | null>(null)
  const [last, setLast] = useState<{ kind: string; quote_id: string; reason: string }[] | null>(null)
  const refresh = useCallback(() => {
    getClock().then(setClock)
    getRuns().then(setRuns)
    fetch('/api/audit').then((r) => r.json()).then(setAudit)
  }, [])
  useEffect(refresh, [refresh])
  useLog(refresh)

  return (
    <div className="mx-auto max-w-4xl space-y-6 px-4 py-6">
      <div>
        <h1 className="text-xl font-semibold">Activity</h1>
        <p className="text-sm text-muted-foreground">Every request the quote desk handled, and each step it took.</p>
      </div>
      {clock && (
        <div className="space-y-2 rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-3">
            <span>
              Business date: <span className="font-medium">{clock.business_date}</span>
            </span>
            <Button size="sm" variant="outline" onClick={() => advanceClock(7).then((r) => { setLast(r.actions); refresh() })}>
              A week passes
            </Button>
            <span className="text-muted-foreground">
              Follow-ups drafted {clock.followups.drafted} · sent after approval {clock.followups.sent} · not sent{' '}
              {clock.followups.rejected}
            </span>
          </div>
          <p className="text-xs text-muted-foreground">
            Simulated time. When days pass, the follow-up agent works on its own: a quote sent 7 days ago with no reply
            gets a follow-up draft (a person approves it), and a quote past its validity date expires.
          </p>
          {last && (
            <p className="text-xs">
              {last.length === 0
                ? 'Nothing was due.'
                : last.map((a) => a.quote_id + ': ' + (a.kind === 'followup' ? 'follow-up drafted' : 'expired') + ' (' + a.reason + ')').join(' · ')}
            </p>
          )}
        </div>
      )}
      {audit && (
        <div className={cn('flex items-center gap-2 rounded-lg border p-3 text-sm', audit.intact ? 'border-emerald-200 bg-emerald-50' : 'border-rose-200 bg-rose-50')}>
          {audit.intact ? <CheckCircle2 className="size-4 text-emerald-600" /> : <ShieldAlert className="size-4 text-rose-600" />}
          {audit.intact
            ? `Event log intact: all ${audit.events} entries match their chain of hashes.`
            : `Event log altered: entry ${audit.first_bad_position} does not match its hash.`}
        </div>
      )}
      <div className="space-y-3">
        {runs.map((run) => (
          <div key={run.run_id} className="rounded-lg border p-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div className="font-medium">
                Request {run.run_id} <span className="font-normal text-muted-foreground">· {ago(run.started_at)}</span>
              </div>
              <div className="text-sm">
                {STATUS[run.status] ?? run.status}
                {run.status !== 'running' && run.status !== 'failed' && (
                  <Link to={`/?quote=${run.run_id.replace('R-', 'Q-')}`} className="ml-2 text-primary underline">
                    open quote
                  </Link>
                )}
              </div>
            </div>
            <ol className="mt-2 space-y-1 text-sm">
              {run.steps.map((s, i) => (
                <li key={i} className="grid grid-cols-[1fr_auto] gap-2">
                  <div>
                    <span className={cn(!s.ok && 'text-destructive')}>{STEP_LABEL[s.step] ?? s.step}</span>
                    <span className="text-muted-foreground"> · {s.detail}</span>
                  </div>
                  <span className="text-xs text-muted-foreground tabular-nums">{(s.seconds * 1000).toFixed(0)} ms</span>
                </li>
              ))}
            </ol>
          </div>
        ))}
        {!runs.length && <p className="text-sm text-muted-foreground">No requests yet.</p>}
      </div>
    </div>
  )
}
