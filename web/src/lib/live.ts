// The live event stream (GET /api/stream). EventSource reconnects by itself and sends
// the last id it saw, so the server resumes exactly where it stopped.

import { useEffect, useRef, useState } from 'react'
import type { Bucket, InboxItem, LogEvent } from './types'

/** Subscribe to the log; `onEvent` runs for every new event. Returns whether connected. */
export function useLog(onEvent: (event: LogEvent) => void): boolean {
  const [connected, setConnected] = useState(false)
  const handler = useRef(onEvent)
  handler.current = onEvent
  useEffect(() => {
    const source = new EventSource('/api/stream?after=-1') // live only; screens load the current state by API
    source.addEventListener('open', () => setConnected(true))
    source.addEventListener('error', () => setConnected(false))
    source.addEventListener('log', (message) =>
      handler.current(JSON.parse((message as MessageEvent).data) as LogEvent),
    )
    return () => source.close()
  }, [])
  return connected
}

/** The inbox tabs, in order. "Done" holds approved and rejected quotes. */
export const TABS = ['ready', 'needs_senior', 'flagged', 'followup', 'done'] as const
export type Tab = (typeof TABS)[number]

export function tabOf(bucket: Bucket): Tab | null {
  if (bucket === 'approved' || bucket === 'rejected' || bucket === 'expired') return 'done'
  return bucket === 'pending' ? null : bucket
}

/** Inbox items per tab, newest first (pure: tested in lib.test.ts). */
export function byTab(items: InboxItem[]): Record<Tab, InboxItem[]> {
  const groups: Record<Tab, InboxItem[]> = { ready: [], needs_senior: [], flagged: [], followup: [], done: [] }
  for (const item of [...items].sort((a, b) => b.last_position - a.last_position)) {
    const tab = tabOf(item.bucket)
    if (tab) groups[tab].push(item)
  }
  return groups
}
