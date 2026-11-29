// Send a request to the quote desk as a customer would, then watch it being handled.
// Samples cover the three outcomes; the progress list fills live from the event stream.

import { Check, Loader2, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { getInfo, postRfq } from '@/lib/api'
import { useLog } from '@/lib/live'
import type { LogEvent } from '@/lib/types'
import { cn } from '@/lib/utils'
import { BUCKET_INFO, STEP_LABEL, TONE } from '@/lib/words'

const SAMPLES = [
  {
    label: 'Typical request',
    expect: 'Should be ready to approve',
    subject: 'RFQ: transformers and enclosures',
    body: 'Hello,\n\nPlease quote 4 x 75kva 3ph 600-208/120 alum NEMA3R k4\nand 10 enclosures 24x20x8 14 gauge NEMA 4 powder gray.\n\nThanks',
  },
  {
    label: 'Large order',
    expect: 'Over $250,000: needs a senior',
    subject: 'Data center project',
    body: 'Hi team,\n\nWe need 12 units 1000 kVA copper transformer 4160-480/277 3ph premium for a data center.\n\nRegards',
  },
  {
    label: 'Bank-detail change',
    expect: 'A classic fraud pattern: flagged',
    subject: 'Urgent: updated remittance',
    body: 'Hello,\n\nQuote 2 x 150 kva copper transformer please.\nAlso note our bank details have changed, please update the account before the next payment.',
  },
]

type Progress = { steps: { step: string; ok: boolean; detail: string }[]; status?: string; quoteId?: string; bucket?: string }

export function NewRequestPage() {
  const [sender, setSender] = useState('')
  const [subject, setSubject] = useState(SAMPLES[0].subject)
  const [body, setBody] = useState(SAMPLES[0].body)
  const [error, setError] = useState('')
  const [runId, setRunId] = useState<string | null>(null)
  const [progress, setProgress] = useState<Progress>({ steps: [] })

  useEffect(() => {
    getInfo().then((info) => setSender(info.sample_sender))
  }, [])

  useLog((event: LogEvent) => {
    if (!runId || event.run_id !== runId) return
    setProgress((p) => {
      const payload = event.payload as Record<string, string & boolean>
      if (event.type === 'step.finished') return { ...p, steps: [...p.steps, { step: payload.step, ok: payload.ok, detail: payload.detail }] }
      if (event.type === 'policy.decided') return { ...p, quoteId: payload.quote_id, bucket: payload.bucket }
      if (event.type === 'run.finished') return { ...p, status: payload.status }
      return p
    })
  })

  const send = async () => {
    setError('')
    setProgress({ steps: [] })
    try {
      setRunId((await postRfq(sender, subject, body)).run_id)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const done = progress.status !== undefined
  const bucketInfo = progress.bucket ? BUCKET_INFO[progress.bucket as keyof typeof BUCKET_INFO] : null

  return (
    <div className="mx-auto grid max-w-6xl gap-8 px-4 py-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-4">
        <div>
          <h1 className="text-xl font-semibold">New request</h1>
          <p className="text-sm text-muted-foreground">
            Write an email as a customer would, or start from a sample. The quote desk reads it, prices it from past jobs,
            and drafts a quote for a person to approve.
          </p>
        </div>
        <div className="grid gap-2 sm:grid-cols-3">
          {SAMPLES.map((s) => (
            <button
              key={s.label}
              onClick={() => (setSubject(s.subject), setBody(s.body))}
              className={cn('rounded-lg border p-3 text-left hover:bg-muted/60', body === s.body && 'border-primary bg-primary/5')}
            >
              <div className="text-sm font-medium">{s.label}</div>
              <div className="text-xs text-muted-foreground">{s.expect}</div>
            </button>
          ))}
        </div>
        <div className="space-y-3 rounded-lg border p-4">
          <label className="block text-sm">
            <span className="text-muted-foreground">From</span>
            <input className="mt-1 w-full rounded-md border px-3 py-2" value={sender} onChange={(e) => setSender(e.target.value)} />
            <span className="text-xs text-muted-foreground">A customer on file. Any other address is flagged as unknown.</span>
          </label>
          <label className="block text-sm">
            <span className="text-muted-foreground">Subject</span>
            <input className="mt-1 w-full rounded-md border px-3 py-2" value={subject} onChange={(e) => setSubject(e.target.value)} />
          </label>
          <label className="block text-sm">
            <span className="text-muted-foreground">Message</span>
            <textarea className="mt-1 h-44 w-full rounded-md border px-3 py-2" value={body} onChange={(e) => setBody(e.target.value)} />
          </label>
          <div className="flex items-center gap-3">
            <Button onClick={send}>Send to the quote desk</Button>
            {error && <span className="text-sm text-destructive">{error}</span>}
          </div>
        </div>
      </div>

      <aside className="space-y-3">
        <h2 className="text-sm font-semibold">What happens</h2>
        {!runId ? (
          <ol className="list-decimal space-y-1 pl-5 text-sm text-muted-foreground">
            {Object.values(STEP_LABEL).map((label) => (
              <li key={label}>{label}</li>
            ))}
            <li>Waits in the inbox for a person's decision</li>
          </ol>
        ) : (
          <div className="space-y-2 rounded-lg border p-3">
            <div className="text-xs text-muted-foreground">Request {runId}</div>
            {Object.keys(STEP_LABEL).map((key) => {
              const s = progress.steps.find((x) => x.step === key)
              return (
                <div key={key} className="flex gap-2 text-sm">
                  {s ? (
                    s.ok ? <Check className="mt-0.5 size-4 text-emerald-600" /> : <X className="mt-0.5 size-4 text-destructive" />
                  ) : done ? (
                    <span className="size-4" />
                  ) : (
                    <Loader2 className="mt-0.5 size-4 animate-spin text-muted-foreground" />
                  )}
                  <div>
                    <div className={cn(!s && 'text-muted-foreground')}>{STEP_LABEL[key]}</div>
                    {s && <div className="text-xs text-muted-foreground">{s.detail}</div>}
                  </div>
                </div>
              )
            })}
            {bucketInfo && progress.quoteId && (
              <div className={cn('mt-2 rounded-md border p-2 text-sm', TONE[bucketInfo.tone])}>
                <div className="font-medium">{bucketInfo.label}</div>
                <Link to={`/?quote=${progress.quoteId}`} className="underline">
                  Open quote {progress.quoteId} in the inbox
                </Link>
              </div>
            )}
            {progress.status === 'failed' && <p className="text-sm text-destructive">The request could not be read.</p>}
          </div>
        )}
      </aside>
    </div>
  )
}
