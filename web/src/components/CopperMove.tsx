// "Copper moves": re-check every open quote with the cost model and send only the firm
// quotes that now earn too little to the inbox (services/reprice.py).

import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { reprice } from '@/lib/api'
import type { RepriceResult } from '@/lib/types'

export function CopperMove({ onDone }: { onDone: () => void }) {
  const [pct, setPct] = useState(12)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<RepriceResult | null>(null)
  const [error, setError] = useState('')
  const run = async () => {
    setBusy(true)
    setError('')
    try {
      setResult(await reprice(pct))
      onDone()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="mb-3 rounded-lg border bg-muted/30 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Metal market:</span>
        <span>if copper moves</span>
        <input
          type="number"
          className="w-20 rounded-md border bg-background px-2 py-1"
          value={pct}
          onChange={(e) => setPct(Number(e.target.value))}
          aria-label="Copper change in percent"
        />
        <span>%,</span>
        <Button size="sm" onClick={run} disabled={busy}>
          {busy ? 'Checking…' : 're-check the open quotes'}
        </Button>
        {error && <span className="text-destructive">{error}</span>}
      </div>
      {result && (
        <p className="mt-2 text-muted-foreground">
          Checked {result.checked} open quotes: {result['index-linked']} are index-linked (metal is adjusted at shipment),{' '}
          {result.keep} keep enough margin, {result['already below']} were already below the floor before the move
          (not blamed on copper), {result['already revised']} already have a revision, and{' '}
          <span className="font-medium text-foreground">{result.revise}</span> firm quote{result.revise === 1 ? '' : 's'} fell
          below the {(result.floor * 100).toFixed(0)}% floor because of the move: a revision is drafted for each, waiting
          below for approval.
        </p>
      )}
    </div>
  )
}
