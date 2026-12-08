import { useEffect, useState, type FormEvent } from 'react'
import { adminApi, useApi } from './admin-api'
import { Notice, PageTitle, formatLabel } from './admin-components'
import { Appointments, Conversations, Knowledge, Properties } from './admin-panels'
import './admin.css'

const tabs = ['Overview', 'Knowledge', 'Properties', 'Appointments', 'Conversations'] as const
type Tab = typeof tabs[number]
type AdminSession = { retention_days: number }
type Latency = { count: number; p50_ms: number | null; p95_ms: number | null }
type Analytics = {
  conversations: number; closed_conversations: number; appointed_viewings: number; queued_support: number
  knowledge_answers: number; knowledge_abstentions: number; knowledge_errors: number
  voice_latency: Record<string, Latency>; tool_outcomes: { tool: string; outcome: string; count: number }[]
}

export function AdminApp() {
  const [session, setSession] = useState<AdminSession | null | undefined>(undefined)
  const [tab, setTab] = useState<Tab>('Overview')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let active = true
    adminApi<AdminSession>('/admin/session').then(data => { if (active) setSession(data) })
      .catch(() => { if (active) setSession(null) })
    const expired = () => { setSession(null); setError('Your session expired. Sign in again.') }
    window.addEventListener('admin-session-expired', expired)
    return () => { active = false; window.removeEventListener('admin-session-expired', expired) }
  }, [])

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const password = new FormData(event.currentTarget).get('password')
    setBusy(true)
    setError('')
    try {
      await adminApi('/admin/login', 'POST', { password })
      setSession(await adminApi<AdminSession>('/admin/session'))
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  async function logout() {
    try { await adminApi('/admin/logout', 'POST'); setSession(null); setTab('Overview') }
    catch (failure) { setError((failure as Error).message) }
  }

  return <div className="admin-shell">
    <header className="admin-header"><a className="admin-brand" href="/admin">Real Estate Voice Agent</a><div>
      <a href="/">Voice console</a>{session && <button className="admin-neutral" onClick={() => void logout()}>Sign out</button>}
    </div></header>
    {session === undefined ? <p className="admin-loading" role="status">Checking session…</p> : !session ?
      <main className="admin-login"><section className="admin-card"><h1>Administrator sign-in</h1>
        <form onSubmit={login}><label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
          <button className="admin-primary" disabled={busy}>Sign in</button>
        </form>{error && <Notice error>{error}</Notice>}</section></main> :
      <main className="admin-main">
        <nav className="admin-nav" aria-label="Management sections">
          <span>Management</span>{tabs.map(item => <button key={item} aria-current={tab === item ? 'page' : undefined}
            onClick={() => { setTab(item); setError('') }}>{item}</button>)}
        </nav>
        <div className="admin-content">
          {error && <Notice error>{error}</Notice>}
          {tab === 'Overview' && <Overview />}
          {tab === 'Knowledge' && <Knowledge />}
          {tab === 'Properties' && <Properties />}
          {tab === 'Appointments' && <Appointments />}
          {tab === 'Conversations' && <Conversations days={session.retention_days} />}
        </div>
      </main>}
  </div>
}

function Overview() {
  const [days, setDays] = useState(30)
  const { data, error, refresh } = useApi<Analytics>(`/admin/analytics?days=${days}`)
  return <><PageTitle title="Overview"><div className="admin-inline">
    <select aria-label="Analytics period" value={days} onChange={event => setDays(Number(event.target.value))}>
      <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
    </select><button className="admin-neutral" onClick={refresh}>Refresh</button></div></PageTitle>
    {error ? <Notice error>{error}</Notice> : !data ? <Notice>Loading analytics…</Notice> : <>
      <div className="metrics-grid">
        <Metric label="Conversations" value={data.conversations} detail={`${data.closed_conversations} closed in this period`} />
        <Metric label="Viewings created" value={data.appointed_viewings} />
        <Metric label="Queued support" value={data.queued_support} />
        <Metric label="Cited knowledge answers" value={data.knowledge_answers} detail={`${data.knowledge_abstentions} abstentions · ${data.knowledge_errors} errors`} />
      </div>
      <div className="overview-panels">
        <section className="admin-card"><h2>Voice processing latency</h2>
          <table><thead><tr><th>Stage</th><th>Samples</th><th>Median</th><th>p95</th></tr></thead><tbody>
            {Object.entries(data.voice_latency).map(([key, row]) => <tr key={key}><td className="capitalize">{key}</td><td>{row.count}</td>
              <td>{formatMs(row.p50_ms)}</td><td>{formatMs(row.p95_ms)}</td></tr>)}
          </tbody></table><p className="admin-muted">Server timing starts when the utterance ends.</p>
        </section>
        <section className="admin-card"><h2>Agent tool outcomes</h2>
          {data.tool_outcomes.length === 0 ? <p className="admin-muted">Tool results appear after the first agent turn.</p> :
            <table><thead><tr><th>Tool</th><th>Outcome</th><th>Count</th></tr></thead><tbody>
              {data.tool_outcomes.map(row => <tr key={`${row.tool}-${row.outcome}`}><td>{formatLabel(row.tool)}</td>
                <td><span className="status-chip">{formatLabel(row.outcome)}</span></td><td>{row.count}</td></tr>)}
            </tbody></table>}
        </section>
      </div>
    </>}</>
}

function Metric({ label, value, detail }: { label: string; value: number; detail?: string }) {
  return <article className="admin-card metric"><h2>{label}</h2><strong>{value.toLocaleString()}</strong>{detail && <p>{detail}</p>}</article>
}

function formatMs(value: number | null) { return value === null ? '—' : `${value.toLocaleString()} ms` }
