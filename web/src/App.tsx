import { FileText } from 'lucide-react'
import { useEffect, useState } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router'
import { getInfo } from '@/lib/api'
import { useLog } from '@/lib/live'
import { cn } from '@/lib/utils'
import { AboutPage } from '@/pages/AboutPage'
import { EvidencePage } from '@/pages/EvidencePage'
import { PolicyPage } from '@/pages/PolicyPage'
import { ActivityPage } from '@/pages/ActivityPage'
import { InboxPage } from '@/pages/InboxPage'
import { NewRequestPage } from '@/pages/NewRequestPage'

const PAGES = [
  { to: '/', label: 'Inbox' },
  { to: '/new', label: 'New request' },
  { to: '/activity', label: 'Activity' },
  { to: '/policy', label: 'Policy' },
  { to: '/evidence', label: 'Evidence' },
  { to: '/about', label: 'About' },
]

function Header() {
  const [model, setModel] = useState('')
  const connected = useLog(() => {})
  useEffect(() => {
    getInfo().then((info) => setModel(info.provider))
  }, [])
  return (
    <header className="shrink-0 border-b bg-background">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2.5">
        <div className="flex items-center gap-2 font-semibold">
          <FileText className="size-5 text-primary" />
          QuoteDesk
        </div>
        <nav className="flex gap-1 text-sm">
          {PAGES.map((p) => (
            <NavLink
              key={p.to}
              to={p.to}
              end
              className={({ isActive }) =>
                cn('rounded-md px-3 py-1.5', isActive ? 'bg-accent font-medium' : 'text-muted-foreground hover:text-foreground')
              }
            >
              {p.label}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
          <span className={cn('size-2 rounded-full', connected ? 'bg-emerald-500' : 'bg-slate-300')} />
          {connected ? 'Live' : 'Connecting'} · reading model: {model === 'fake' ? 'rules (no AI key needed)' : model}
        </div>
      </div>
      <div className="border-t bg-muted/40 text-center text-xs text-muted-foreground">
        Demo for Lakeshore Group, a fictional electrical-equipment maker. All company data is synthetic.
      </div>
    </header>
  )
}

/** The shell: header with the pages, then the page filling the rest of the screen. */
export default function App() {
  return (
    <BrowserRouter>
      <div className="flex h-dvh flex-col bg-background text-foreground">
        <Header />
        <main className="min-h-0 flex-1 overflow-y-auto">
          <Routes>
            <Route path="/" element={<InboxPage />} />
            <Route path="/new" element={<NewRequestPage />} />
            <Route path="/activity" element={<ActivityPage />} />
            <Route path="/policy" element={<PolicyPage />} />
            <Route path="/evidence" element={<EvidencePage />} />
            <Route path="/about" element={<AboutPage />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}
