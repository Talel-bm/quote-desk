// Plain-language text for states and steps, kept in one place so every page says the
// same thing the same way (one status vocabulary: research report v2-06).

import type { Bucket } from './types'

export const BUCKET_INFO: Record<Bucket, { label: string; tab: string; explain: string; tone: string }> = {
  pending: { label: 'Being prepared', tab: 'Being prepared', explain: 'The quote desk is still working on this request.', tone: 'slate' },
  ready: {
    label: 'Ready to approve',
    tab: 'Ready to approve',
    explain: 'Any estimator can approve this quote.',
    tone: 'green',
  },
  needs_senior: {
    label: 'Needs a senior',
    tab: 'Needs a senior',
    explain: 'Only a senior estimator can approve this quote.',
    tone: 'amber',
  },
  flagged: {
    label: 'Flagged: do not act',
    tab: 'Flagged',
    explain: 'Something in the message needs checking outside the quote desk. Nobody can approve it here.',
    tone: 'rose',
  },
  approved: { label: 'Approved', tab: 'Done', explain: 'Approved. The reply is queued in the outbox.', tone: 'blue' },
  rejected: { label: 'Rejected', tab: 'Done', explain: 'Rejected. No reply will be sent.', tone: 'slate' },
  followup: {
    label: 'Follow-up to approve',
    tab: 'Follow-ups',
    explain: 'The quote was sent a week ago with no reply. The follow-up agent drafted a reminder; a person approves it before it goes out.',
    tone: 'blue',
  },
  expired: { label: 'Expired', tab: 'Done', explain: 'Past its validity date: no longer offered at this price.', tone: 'slate' },
}

export const TONE: Record<string, string> = {
  green: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  amber: 'border-amber-200 bg-amber-50 text-amber-800',
  rose: 'border-rose-200 bg-rose-50 text-rose-800',
  blue: 'border-blue-200 bg-blue-50 text-blue-800',
  slate: 'border-slate-200 bg-slate-50 text-slate-700',
}

export const STEP_LABEL: Record<string, string> = {
  extract: 'Read the request',
  screen: 'Checked the sender and warnings',
  price: 'Estimated the cost',
  draft: 'Drafted the quote and applied the rules',
}

export const OPTION_LABEL: Record<string, string> = {
  kva: 'Power (kVA)',
  primary_v: 'Primary voltage',
  secondary_v: 'Secondary voltage',
  phase: 'Phase',
  winding: 'Winding',
  k_factor: 'K-factor',
  enclosure: 'Enclosure',
  efficiency: 'Efficiency',
  size: 'Size (in)',
  gauge: 'Steel gauge',
  finish: 'Finish',
  nema_rating: 'NEMA rating',
}

export const familyName = (family: string) =>
  ({ transformer: 'Dry-type transformer', enclosure: 'Electrical enclosure' })[family] ?? family

export const money = (value: number, cents = false) =>
  value.toLocaleString('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: cents ? 2 : 0,
    maximumFractionDigits: cents ? 2 : 0,
  })

/** "3 min ago", "2 h ago", or a date, from an ISO timestamp. */
export function ago(iso: string, now: Date = new Date()): string {
  const seconds = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000)
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`
  return new Date(iso).toLocaleDateString('en-CA')
}
