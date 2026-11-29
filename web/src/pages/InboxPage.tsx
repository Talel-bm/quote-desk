// The approval inbox: tabs by what needs doing, a list on the left, the open quote on
// the right (research v2-06: Linear triage, Ramp's three buckets, NN/g dense lists).

import { Inbox } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { CopperMove } from '@/components/CopperMove'
import { QuoteView } from '@/components/QuoteView'
import { getInbox, getQuote } from '@/lib/api'
import { TABS, type Tab, byTab, tabOf, useLog } from '@/lib/live'
import type { InboxItem, Quote } from '@/lib/types'
import { cn } from '@/lib/utils'
import { BUCKET_INFO, TONE, ago, money } from '@/lib/words'

const TAB_LABEL: Record<Tab, string> = {
  ready: 'Ready to approve',
  needs_senior: 'Needs a senior',
  flagged: 'Flagged',
  followup: 'Follow-ups',
  done: 'Done',
}

function Row({ item, active, onOpen }: { item: InboxItem; active: boolean; onOpen: () => void }) {
  const info = BUCKET_INFO[item.bucket]
  return (
    <button
      onClick={onOpen}
      className={cn(
        'w-full border-b px-3 py-3 text-left hover:bg-muted/60',
        active && 'bg-primary/5 shadow-[inset_3px_0_0_var(--color-primary)]',
      )}
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate font-medium">{item.customer}</span>
        <span className="shrink-0 font-medium tabular-nums">{money(item.total)}</span>
      </div>
      <div className="mt-0.5 flex items-baseline justify-between gap-2 text-xs text-muted-foreground">
        <span className="truncate">{item.summary}</span>
        <span className="shrink-0">{item.created_at ? ago(item.created_at) : ''}</span>
      </div>
      {item.bucket === 'approved' || item.bucket === 'rejected' || item.bucket === 'expired' ? (
        <span className={cn('mt-1 inline-block rounded border px-1.5 text-xs', TONE[info.tone])}>{info.label}</span>
      ) : null}
    </button>
  )
}

export function InboxPage() {
  const [items, setItems] = useState<InboxItem[]>([])
  const [quote, setQuote] = useState<Quote | null>(null)
  const [params, setParams] = useSearchParams()
  const selected = params.get('quote')
  const groups = byTab(items)
  const selectedItem = items.find((i) => i.quote_id === selected)
  const [tab, setTab] = useState<Tab>('ready')

  const refresh = useCallback(() => {
    getInbox().then(setItems)
  }, [])
  useEffect(refresh, [refresh])
  useLog(refresh)
  useEffect(() => {
    if (!selected) return setQuote(null)
    getQuote(selected).then(setQuote, () => setQuote(null))
  }, [selected, items])
  useEffect(() => {
    const t = selectedItem && tabOf(selectedItem.bucket)
    if (t) setTab(t)
  }, [selectedItem])

  const open = (id: string) => setParams({ quote: id })
  const list = groups[tab]

  return (
    <div className="mx-auto flex h-full max-w-7xl flex-col px-4 py-4">
      <CopperMove onDone={refresh} />
      <div className="mb-3 flex flex-wrap gap-1 border-b">
        {TABS.map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={cn(
              '-mb-px border-b-2 px-3 py-2 text-sm',
              tab === t ? 'border-primary font-medium text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {TAB_LABEL[t]}
            <span className="ml-1.5 rounded-full bg-muted px-1.5 text-xs tabular-nums">{groups[t].length}</span>
          </button>
        ))}
      </div>
      <div className="grid min-h-0 flex-1 gap-6 md:grid-cols-[20rem_1fr]">
        <div className="overflow-y-auto rounded-lg border">
          {list.length ? (
            list.map((item) => (
              <Row key={item.quote_id} item={item} active={item.quote_id === selected} onOpen={() => open(item.quote_id)} />
            ))
          ) : (
            <p className="p-4 text-sm text-muted-foreground">Nothing here.</p>
          )}
        </div>
        <div className="min-w-0 overflow-y-auto pb-8">
          {quote ? (
            <QuoteView quote={quote} onDecided={refresh} />
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-sm text-muted-foreground">
              <Inbox className="size-8" />
              {items.length ? (
                <p>Pick a quote on the left to review it.</p>
              ) : (
                <p>
                  The inbox is empty. <Link to="/new" className="text-primary underline">Send a sample request</Link> to see the
                  quote desk work.
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
