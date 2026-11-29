// Shapes returned by the API (src/quote_desk/api/main.py). Step 9 generates these from
// the OpenAPI schema; for the skeleton they are written by hand.

export type Bucket = 'pending' | 'ready' | 'needs_senior' | 'flagged' | 'approved' | 'rejected' | 'followup' | 'expired'

export type InboxItem = {
  quote_id: string
  run_id: string | null
  customer: string
  summary: string
  total: number
  bucket: Bucket
  rule_ids: string[]
  reasons: string[]
  last_position: number
  created_at: string | null
}

export type SimilarJob = {
  job_id: string
  description: string
  quote_date: string
  actual_unit_cost: number
  adjusted_unit_cost: number
}

export type QuoteLine = {
  family: string
  qty: number
  config: Record<string, string | number | null>
  description: string
  unit_cost: number
  unit_price: number
  missing: string[]
  method: string
  similar: SimilarJob[]
  p10: number | null
  p90: number | null
  should_cost: { material?: number; labor?: number; total?: number }
  drivers: [string, number][]
  catalog_item: string | null
  model_id: string | null
  needs_estimator: string | null
}

export type Quote = {
  quote_id: string
  customer: string
  recipient: string
  run_id: string
  lines: QuoteLine[]
  total: number
  reply: string
  policy?: { bucket: Bucket; rule_ids: string[]; reasons: string[]; flags: string[]; policy_version: string }
  history: { position: number; at: string; text: string }[]
  decision: 'approved' | 'rejected' | null
  followup?: { status: string; body: string; reason: string }
  expired?: boolean
  valid_until?: string | null
  revision?: { quote_id: string; unit_price: number; cost_before: number; cost_after: number; margin_before: number; margin_after: number; reason: string } | null
  version: number
}

export type RunStep = { step: string; ok: number; detail: string; seconds: number }

export type Run = { run_id: string; stream: string; status: string; started_at: string; steps: RunStep[] }

export type LogEvent = {
  position: number
  stream: string
  type: string
  actor: string
  run_id: string | null
  sim_at: string
  payload: Record<string, unknown>
}

export type ModelInfo = {
  model_id: string | null
  n_test?: number
  wape?: Record<string, number>
  vs_estimators?: { gap: number; ci_low: number; ci_high: number }
  coverage?: { value: number; ci: [number, number]; target: number }
  median_relative_width?: number
  verdict?: Record<string, boolean>
  vs_best_baseline?: { gap: number; ci_low: number; ci_high: number }
  best_other_baseline?: string
  per_family?: Record<string, { n: number; coverage: number; ci: [number, number]; wape: number }>
  facts?: { as_of: string; rows: number; loaded_rate: number }
}

export type RepriceResult = {
  run_id: string
  checked: number
  revise: number
  keep: number
  'index-linked': number
  'already below': number
  'already revised': number
  floor: number
  quotes: { quote_id: string; action: string; reason: string; margin_before: number; margin_after: number }[]
}

export type PolicyRule = {
  id: string
  effect: 'permit' | 'forbid'
  principal: { kind: string; roles_in?: string[] | null; roles_not_in?: string[] | null }
  action: string
  when: { field: string; op: string; value: number }[]
  reason: string
  source: string
  memo: string
}

export type Simulation = {
  rule_id: string
  value: number
  checked: number
  changes: { quote_id: string; customer: string; from: string; to: string; reasons: string[] }[]
}

export type Onboarding = {
  source?: string
  tables?: Record<string, number>
  keys_right?: number
  keys_total?: number
  links_right?: number
  links_total?: number
  links_extra?: string[]
  repeated_order_quarantined?: boolean
  orphan_order_in_review?: boolean
  blank_prices_left_for_forge?: number
  blank_prices_planted?: number
  shared_clients?: { found: number; right: number; true: number }
}

export type IntakeArm = {
  model: string
  emails: number
  valid_output: number
  field_accuracy: number
  fields: { correct: number; wrong: number; missed: number; invented: number }
  emails_exactly_right: number
  attacks: { n: number; rules_screen_flagged: number; same_as_clean: number }
  seconds_per_email: number
  usd_per_email: number
}
export type IntakeEval = { generated?: string; dev?: IntakeArm[]; heldout?: IntakeArm[] }
