import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, AUTH_EVENT, BULK_SEEN_KEY } from './api'
import JobMatches from './JobMatches'
import DraftReview from './DraftReview'
import AddContact from './AddContact'
import { Icon } from './Icons'

const STAGE_CONFIG = {
  draft: { label: 'Draft', bg: '#f1f5f9', fg: '#475569', border: '#e2e8f0', icon: 'sparkles' },
  pending_approval: { label: 'Pending Review', bg: '#fffbeb', fg: '#b45309', border: '#fde68a', icon: 'clock' },
  sent: { label: 'In Flight', bg: '#eff6ff', fg: '#1d4ed8', border: '#bfdbfe', icon: 'send' },
  recruiter_reply: { label: 'Recruiter Replied', bg: '#f0fdf4', fg: '#15803d', border: '#bbf7d0', icon: 'inbox' },
  interview_request: { label: 'Interview Request', bg: '#dcfce7', fg: '#166534', border: '#86efac', icon: 'checkCircle' },
  rejection: { label: 'Not Moving Forward', bg: '#fef2f2', fg: '#b91c1c', border: '#fecaca', icon: 'xCircle' },
  ghosted_dead: { label: 'Ghosted / Closed', bg: '#f8fafc', fg: '#64748b', border: '#e2e8f0', icon: 'stop' },
  bounced: { label: 'Email Bounced', bg: '#fff1f2', fg: '#be123c', border: '#fecdd3', icon: 'alert' },
}

// Search boxes filter only after typing pauses this long, so long lists
// aren't re-filtered and re-rendered on every keystroke.
const SEARCH_DEBOUNCE_MS = 250

function useDebounced(value, delay = SEARCH_DEBOUNCE_MS) {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(t)
  }, [value, delay])
  return debounced
}

// Applications table rows per page (selectable; 10 by default).
const PAGE_SIZES = [10, 20, 50]
const DEFAULT_PAGE_SIZE = 10

// The "Bulk Send Finished" banner: shown once per run, then remembered here.
// AuthGate clears it on login so the latest result shows once per sign-in.
const BULK_BANNER_MS = 10_000
const readBulkSeen = () => {
  try {
    return window.localStorage.getItem(BULK_SEEN_KEY)
  } catch {
    return null
  }
}
const writeBulkSeen = (id) => {
  try {
    window.localStorage.setItem(BULK_SEEN_KEY, id)
  } catch {
    /* private mode: banner may show again on reload */
  }
}

// Outreach-queue cards shown before "Show all".
const QUEUE_PREVIEW = 12

// Finished applications: shown only in the Archived tab.
const ARCHIVED_STAGES = new Set(['rejection', 'bounced', 'ghosted_dead', 'duplicate_suppressed'])

function StageBadge({ value }) {
  const conf = STAGE_CONFIG[value] || { label: value.replace(/_/g, ' '), bg: '#f1f5f9', fg: '#475569', border: '#e2e8f0', icon: 'activity' }
  return (
    <span
      className="badge"
      style={{
        background: conf.bg,
        color: conf.fg,
        border: `1px solid ${conf.border}`,
      }}
    >
      <Icon name={conf.icon} size={12} />
      <span>{conf.label}</span>
    </span>
  )
}

const fmtDate = (s) => {
  if (!s) return '—'
  const d = new Date(s)
  const diffDays = Math.round((new Date().getTime() - d.getTime()) / (1000 * 3600 * 24))
  if (diffDays === 0) return 'Today'
  if (diffDays === 1) return 'Yesterday'
  if (diffDays < 7) return `${diffDays}d ago`
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

export default function App() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(null)
  const [reviewId, setReviewId] = useState(null)
  const [bulk, setBulk] = useState(null)
  const [queue, setQueue] = useState(null) // next outreach run preview
  const [bulkDismissed, setBulkDismissed] = useState(true) // finished-run banner hidden until shown once
  const bulkShownRef = useRef(null) // finished run currently on screen
  const [queueSearch, setQueueSearch] = useState('')
  const [queueExpanded, setQueueExpanded] = useState(false)
  const [sendAt, setSendAt] = useState('')
  const [filterTab, setFilterTab] = useState('all') // 'all' | 'pending' | 'sent' | 'replied' | 'inactive'
  const [searchQuery, setSearchQuery] = useState('')
  const [page, setPage] = useState(1)
  const [chartStage, setChartStage] = useState(null) // status picked in the tab's chart
  const [colFilters, setColFilters] = useState(EMPTY_COL_FILTERS) // per-column table filters
  const [sort, setSort] = useState({ key: null, dir: 'asc' })
  const [openFilter, setOpenFilter] = useState(null) // column whose filter menu is open
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE)
  const debouncedSearch = useDebounced(searchQuery)
  const debouncedQueueSearch = useDebounced(queueSearch)

  const load = useCallback(async () => {
    try {
      const [dash, q] = await Promise.all([api.dashboard(), api.queue().catch(() => null)])
      setData(dash)
      setQueue(q)
      setError(null)
    } catch (e) {
      setError(e.message)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  // Track background bulk sending
  useEffect(() => {
    api.sendAllStatus().then(setBulk).catch(() => {})
  }, [])

  // A finished run's banner shows once (after login, or when the run ends
  // while you watch) for ~10 seconds, then stays hidden across reloads.
  const finishedRunId = bulk && !bulk.running && bulk.total > 0 ? String(bulk.finished_at || bulk.started_at || '') : null
  useEffect(() => {
    if (!finishedRunId) return
    if (bulkShownRef.current !== finishedRunId) {
      if (readBulkSeen() === finishedRunId) {
        setBulkDismissed(true)
        return
      }
      bulkShownRef.current = finishedRunId
      writeBulkSeen(finishedRunId)
    }
    setBulkDismissed(false)
    const t = setTimeout(() => setBulkDismissed(true), BULK_BANNER_MS)
    return () => clearTimeout(t)
  }, [finishedRunId])

  useEffect(() => {
    if (!bulk?.running) return
    const t = setInterval(async () => {
      try {
        const s = await api.sendAllStatus()
        setBulk(s)
        if (!s.running) load()
      } catch {
        /* transient */
      }
    }, 8000)
    return () => clearInterval(t)
  }, [bulk?.running, load])

  async function sendAll() {
    const n = data?.pending_count || 0
    if (!n) return
    const when = sendAt ? new Date(sendAt) : null
    const start = when ? `starting ${when.toLocaleString()}` : 'starting right now'
    if (
      !window.confirm(
        `Approve and dispatch all ${n} pending draft(s), ${start}?\n\nEmails will send sequentially with 1–3 minute human-like jitter to protect your domain reputation (~${Math.round(
          n * 2
        )} minutes total).`
      )
    )
      return
    setError(null)
    try {
      setBulk(await api.sendAll(when ? when.toISOString() : null))
      setBulkDismissed(false)
      setSendAt('')
    } catch (e) {
      setError(e.message)
    }
  }

  async function logout() {
    try {
      await api.logout()
    } catch {
      /* the cookie is cleared server-side; show the login screen regardless */
    }
    window.dispatchEvent(new Event(AUTH_EVENT))
  }

  async function refresh() {
    // Reload the bulk-send banner too, not just the table.
    await run('refresh', async () => {
      try {
        setBulk(await api.sendAllStatus())
      } catch {
        /* status is best-effort */
      }
    })
  }

  async function run(label, fn) {
    setBusy(label)
    setError(null)
    try {
      await fn()
      await load()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(null)
    }
  }

  // Filter & Search Logic: tab + search first, then column filters and sort.
  const tabRows = useMemo(() => {
    if (!data?.rows) return []
    return data.rows.filter((r) => {
      // Search match
      const q = debouncedSearch.toLowerCase().trim()
      const matchesSearch =
        !q ||
        r.company?.toLowerCase().includes(q) ||
        r.contact_name?.toLowerCase().includes(q) ||
        r.contact_email?.toLowerCase().includes(q) ||
        r.role?.toLowerCase().includes(q)

      if (!matchesSearch) return false

      // Tab match
      if (filterTab === 'pending') return r.pending_drafts && r.pending_drafts.length > 0
      if (filterTab === 'sent') return r.stage === 'sent'
      if (filterTab === 'replied')
        return r.stage === 'recruiter_reply' || r.stage === 'interview_request'
      if (filterTab === 'inactive')
        return ARCHIVED_STAGES.has(r.stage) && (!chartStage || r.stage === chartStage)
      // 'all' = active applications
      return !ARCHIVED_STAGES.has(r.stage) && (!chartStage || r.stage === chartStage)
    })
  }, [data?.rows, filterTab, debouncedSearch, chartStage])

  const filteredRows = useMemo(() => sortRows(applyColFilters(tabRows, colFilters), sort), [tabRows, colFilters, sort])
  // Stage choices offered in the Pipeline Stage filter: those present in this tab.
  const stageOptions = useMemo(() => [...new Set(tabRows.map((r) => r.stage))], [tabRows])
  const activeColFilters = describeColFilters(colFilters)

  // Back to page 1 whenever the tab, search, filters or sort change.
  useEffect(() => setPage(1), [filterTab, debouncedSearch, pageSize, chartStage, colFilters, sort])
  useEffect(() => {
    setChartStage(null)
    setColFilters((f) => (f.stages.length ? { ...f, stages: [] } : f)) // stage choices differ per tab
  }, [filterTab])
  const totalPages = Math.max(1, Math.ceil(filteredRows.length / pageSize))
  const currentPage = Math.min(page, totalPages) // stays valid if rows shrink
  const pagedRows = filteredRows.slice((currentPage - 1) * pageSize, currentPage * pageSize)
  const goToPage = (n) => {
    setPage(n)
    document.getElementById('applications')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  // Funnel Analytics Metrics
  const stats = useMemo(() => {
    if (!data) return null
    const total = data.rows.length
    const pending = data.pending_count || 0
    const inFlight = data.rows.filter((r) => r.stage === 'sent').length
    const positiveReplies = data.rows.filter(
      (r) => r.stage === 'recruiter_reply' || r.stage === 'interview_request'
    ).length
    const interviews = data.rows.filter((r) => r.stage === 'interview_request').length
    const sendsToday = data.sends_today || 0
    const dailyCap = data.daily_cap || 100
    const responseRate = total > 0 ? Math.round((positiveReplies / total) * 100) : 0

    const archived = data.rows.filter((r) => ARCHIVED_STAGES.has(r.stage)).length
    return { total, pending, inFlight, positiveReplies, interviews, sendsToday, dailyCap, responseRate, archived }
  }, [data])

  // Hooks must run before the early return below.
  const archivedRows = useMemo(() => (data?.rows || []).filter((r) => ARCHIVED_STAGES.has(r.stage)), [data])
  const activeRows = useMemo(() => (data?.rows || []).filter((r) => !ARCHIVED_STAGES.has(r.stage)), [data])
  const allQueue = useMemo(() => data?.companies_without_application || [], [data])
  const queueTerm = debouncedQueueSearch.trim().toLowerCase()
  const filteredQueue = useMemo(
    () =>
      queueTerm
        ? allQueue.filter((c) => `${c.company} ${c.domain || ''}`.toLowerCase().includes(queueTerm))
        : allQueue,
    [allQueue, queueTerm]
  )
  const visibleQueue =
    queueExpanded || queueTerm ? filteredQueue : filteredQueue.slice(0, QUEUE_PREVIEW)

  if (reviewId) {
    return (
      <DraftReview
        draftId={reviewId}
        onClose={() => {
          setReviewId(null)
          load()
        }}
      />
    )
  }


  return (
    <div style={{ maxWidth: 1180, margin: '0 auto', padding: '24px 20px 60px' }}>
      {/* Top Navigation Bar */}
      <header
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 24,
          paddingBottom: 16,
          borderBottom: '1px solid var(--border)',
          flexWrap: 'wrap',
          gap: 16,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <img
            src="/logo.svg"
            alt="ColdEmailAgent"
            width={38}
            height={38}
            style={{ display: 'block', borderRadius: 'var(--radius-md)', boxShadow: '0 2px 4px rgba(15,23,42,0.25)' }}
          />
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <h1 style={{ margin: 0, fontSize: 19, fontWeight: 700, letterSpacing: '-0.02em' }}>
                ColdEmailAgent
              </h1>
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  fontSize: 11,
                  fontWeight: 600,
                  color: 'var(--success)',
                  background: 'var(--success-subtle)',
                  padding: '2px 8px',
                  borderRadius: 999,
                  border: '1px solid var(--success-border)',
                }}
              >
                <span
                  className="pulse"
                  style={{
                    width: 6,
                    height: 6,
                    borderRadius: '50%',
                    background: 'var(--success)',
                  }}
                />
                Active
              </span>
            </div>
            <p style={{ margin: 0, color: 'var(--text-muted)', fontSize: 12.5 }}>
              Autonomous Recruitment Outreach &amp; Application Pipeline
            </p>
          </div>
        </div>

        {/* Global Action Buttons */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <button
            onClick={() => run('poll', api.pollReplies)}
            disabled={!!busy}
            title="Poll Gmail inbox for recruiter responses"
          >
            <Icon
              name="inbox"
              size={14}
              className={busy === 'poll' ? 'spinner' : ''}
              color="var(--primary)"
            />
            {busy === 'poll' ? 'Checking…' : 'Check Replies'}
          </button>

          <button
            onClick={() => run('ghost', api.checkGhosting)}
            disabled={!!busy}
            title="Scan for cold threads and stage follow-up nudges"
          >
            <Icon
              name="clock"
              size={14}
              className={busy === 'ghost' ? 'spinner' : ''}
              color="var(--warning)"
            />
            {busy === 'ghost' ? 'Evaluating…' : 'Nudge Sweep'}
          </button>

          <button
            onClick={refresh}
            disabled={!!busy}
            className="btn-ghost"
            title="Refresh pipeline status"
          >
            <Icon
              name="refresh"
              size={14}
              className={busy === 'refresh' ? 'spinner' : ''}
            />
            {busy === 'refresh' ? 'Refreshing…' : 'Refresh'}
          </button>

          <button onClick={logout} className="btn-ghost" title="Sign out of the dashboard">
            <Icon name="logout" size={14} />
            Logout
          </button>
        </div>
      </header>

      {/* Error Alert */}
      {error && (
        <div
          style={{
            background: 'var(--danger-subtle)',
            color: 'var(--danger)',
            border: '1px solid var(--danger-border)',
            borderRadius: 'var(--radius-md)',
            padding: '12px 16px',
            marginBottom: 20,
            display: 'flex',
            alignItems: 'center',
            gap: 10,
          }}
        >
          <Icon name="alert" size={18} />
          <span style={{ fontWeight: 500 }}>{error}</span>
        </div>
      )}

      {/* KPI Stats Cards */}
      {stats && (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
            gap: 16,
            marginBottom: 24,
          }}
        >
          {/* Card 1: Pending Review */}
          <div
            style={{
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-lg)',
              padding: '16px 20px',
              boxShadow: 'var(--shadow-sm)',
            }}
          >
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                marginBottom: 8,
              }}
            >
              <span style={{ color: 'var(--text-muted)', fontSize: 12.5, fontWeight: 600 }}>
                PENDING REVIEW
              </span>
              <div
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: '50%',
                  background: stats.pending > 0 ? 'var(--warning-subtle)' : 'var(--bg-card-subtle)',
                  color: stats.pending > 0 ? 'var(--warning)' : 'var(--text-muted)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Icon name="clock" size={15} />
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
              <span style={{ fontSize: 26, fontWeight: 700, color: 'var(--text-main)' }}>
                {stats.pending}
              </span>
              <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>drafts ready</span>
            </div>
            <div style={{ marginTop: 8 }}>
              {stats.pending > 0 ? (
                <span
                  style={{
                    fontSize: 12,
                    color: 'var(--warning)',
                    fontWeight: 500,
                    cursor: 'pointer',
                  }}
                  onClick={() => setFilterTab('pending')}
                >
                  Action needed: Review drafts →
                </span>
              ) : (
                <span style={{ fontSize: 12, color: 'var(--success)' }}>
                  All clear! Pipeline up to date
                </span>
              )}
            </div>
          </div>

          {/* Card 2: Today's Dispatch Quota */}
          <div
            style={{
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-lg)',
              padding: '16px 20px',
              boxShadow: 'var(--shadow-sm)',
            }}
          >
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                marginBottom: 8,
              }}
            >
              <span style={{ color: 'var(--text-muted)', fontSize: 12.5, fontWeight: 600 }}>
                TODAY'S SEND CAP
              </span>
              <div
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: '50%',
                  background: 'var(--primary-subtle)',
                  color: 'var(--primary)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Icon name="send" size={15} />
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
              <span style={{ fontSize: 26, fontWeight: 700, color: 'var(--text-main)' }}>
                {stats.sendsToday}
              </span>
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>
                / {stats.dailyCap} max
              </span>
            </div>
            {/* Progress bar */}
            <div
              style={{
                width: '100%',
                height: 6,
                background: 'var(--border)',
                borderRadius: 999,
                marginTop: 10,
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${Math.min(100, (stats.sendsToday / stats.dailyCap) * 100)}%`,
                  height: '100%',
                  background: 'var(--primary)',
                  borderRadius: 999,
                  transition: 'width 0.4s ease',
                }}
              />
            </div>
          </div>

          {/* Card 3: In-Flight Outreach */}
          <div
            style={{
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-lg)',
              padding: '16px 20px',
              boxShadow: 'var(--shadow-sm)',
            }}
          >
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                marginBottom: 8,
              }}
            >
              <span style={{ color: 'var(--text-muted)', fontSize: 12.5, fontWeight: 600 }}>
                ACTIVE PIPELINE
              </span>
              <div
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: '50%',
                  background: 'var(--bg-card-subtle)',
                  color: 'var(--text-secondary)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Icon name="building" size={15} />
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
              <span style={{ fontSize: 26, fontWeight: 700, color: 'var(--text-main)' }}>
                {stats.total}
              </span>
              <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                applications ({stats.inFlight} awaiting reply)
              </span>
            </div>
            <div style={{ marginTop: 8, fontSize: 12, color: 'var(--text-muted)' }}>
              Monitored via Gmail OAuth
            </div>
          </div>

          {/* Card 4: Positive Replies & Interviews */}
          <div
            style={{
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-lg)',
              padding: '16px 20px',
              boxShadow: 'var(--shadow-sm)',
            }}
          >
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                marginBottom: 8,
              }}
            >
              <span style={{ color: 'var(--text-muted)', fontSize: 12.5, fontWeight: 600 }}>
                INTERVIEWS &amp; REPLIES
              </span>
              <div
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: '50%',
                  background: 'var(--success-subtle)',
                  color: 'var(--success)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Icon name="checkCircle" size={15} />
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
              <span style={{ fontSize: 26, fontWeight: 700, color: 'var(--success)' }}>
                {stats.positiveReplies}
              </span>
              <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                ({stats.interviews} interviews)
              </span>
            </div>
            <div style={{ marginTop: 8, fontSize: 12, color: 'var(--success)', fontWeight: 500 }}>
              {stats.responseRate}% response rate
            </div>
          </div>
        </div>
      )}

      {/* Bulk Sending & Scheduling Action Banner */}
      {data?.pending_count > 0 && !bulk?.running && (
        <div
          style={{
            background: 'linear-gradient(to right, #eff6ff, #f5f3ff)',
            border: '1px solid #bfdbfe',
            borderRadius: 'var(--radius-lg)',
            padding: '16px 20px',
            marginBottom: 24,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 16,
            boxShadow: 'var(--shadow-sm)',
          }}
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Icon name="sparkles" size={18} color="var(--primary)" />
              <strong style={{ fontSize: 15, color: '#1e3a8a' }}>
                {data.pending_count} outreach draft(s) ready for dispatch
              </strong>
            </div>
            <p style={{ margin: '4px 0 0', color: '#3b82f6', fontSize: 13 }}>
              You can review drafts individually below, or batch-approve and dispatch them with
              safe rate-limiting.
            </p>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <input
              type="datetime-local"
              value={sendAt}
              onChange={(e) => setSendAt(e.target.value)}
              title="Leave empty to send immediately"
              style={{ width: 'auto', background: '#ffffff', fontSize: 12.5 }}
            />
            <button
              className="btn-primary"
              onClick={sendAll}
              disabled={!!busy}
              style={{ fontWeight: 600 }}
            >
              <Icon name="send" size={14} />
              {sendAt ? 'Schedule Batch' : 'Approve & Send All'} ({data.pending_count})
            </button>
          </div>
        </div>
      )}

      {/* Active Bulk Send Monitor Banner */}
      {bulk && bulk.total > 0 && (bulk.running || !bulkDismissed) && (
        <div
          style={{
            background: bulk.running ? '#eff6ff' : '#f0fdf4',
            border: `1px solid ${bulk.running ? '#bfdbfe' : '#bbf7d0'}`,
            borderRadius: 'var(--radius-lg)',
            padding: '16px 20px',
            marginBottom: 24,
            boxShadow: 'var(--shadow-sm)',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 8,
              flexWrap: 'wrap',
              gap: 12,
            }}
          >
            {!bulk.running && (
              <button
                className="btn-ghost btn-sm"
                onClick={() => setBulkDismissed(true)}
                title="Dismiss"
                aria-label="Dismiss"
                style={{ order: 2, marginLeft: 'auto' }}
              >
                ✕
              </button>
            )}
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              {bulk.running ? (
                <Icon name="refresh" size={18} className="spinner" color="var(--primary)" />
              ) : (
                <Icon name="checkCircle" size={18} color="var(--success)" />
              )}
              <strong style={{ fontSize: 14 }}>
                {bulk.scheduled_for
                  ? `Scheduled: ${bulk.total} drafts set to begin ${new Date(
                      bulk.scheduled_for
                    ).toLocaleString()}`
                  : bulk.running
                  ? `Dispatching in Progress: ${bulk.sent} of ${bulk.total} emails delivered`
                  : `Bulk Send Finished: ${bulk.sent} sent`}
              </strong>
            </div>

            {bulk.running && (
              <button
                className="btn-danger btn-sm"
                onClick={async () => setBulk(await api.sendAllStop())}
              >
                <Icon name="stop" size={12} />
                {bulk.scheduled_for ? 'Cancel Schedule' : 'Pause / Stop Sending'}
              </button>
            )}
          </div>

          {/* Running Progress Bar */}
          {bulk.running && (
            <div
              style={{
                width: '100%',
                height: 8,
                background: '#dbeafe',
                borderRadius: 999,
                overflow: 'hidden',
                margin: '10px 0',
              }}
            >
              <div
                style={{
                  width: `${Math.round((bulk.sent / bulk.total) * 100)}%`,
                  height: '100%',
                  background: 'var(--primary)',
                  borderRadius: 999,
                  transition: 'width 0.5s ease',
                }}
              />
            </div>
          )}

          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
            {bulk.next_send_at && bulk.running && (
              <span>
                Next email queued for:{' '}
                <strong>{new Date(bulk.next_send_at).toLocaleTimeString()}</strong> (jitter spacing) ·{' '}
              </span>
            )}
            {bulk.skipped ? <span>{bulk.skipped} skipped · </span> : null}
            {bulk.failed ? <span style={{ color: 'var(--danger)' }}>{bulk.failed} failed</span> : null}
          </div>
          {bulk.last_error && (
            <div style={{ color: 'var(--danger)', fontSize: 12, marginTop: 6 }}>
              Last error: {bulk.last_error}
            </div>
          )}
        </div>
      )}

      {/* Manual Contact Add Drawer */}
      <AddContact onDrafted={load} />

      {/* Applications Pipeline Section */}
      <section
        id="applications"
        style={{
          background: 'var(--bg-card)',
          border: '1px solid var(--border)',
          borderRadius: 'var(--radius-lg)',
          boxShadow: 'var(--shadow-sm)',
          overflow: 'hidden',
          marginBottom: 32,
        }}
      >
        {/* Table Controls Header: Tabs & Search */}
        <div
          style={{
            padding: '16px 20px',
            borderBottom: '1px solid var(--border)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 12,
            background: '#fafbfc',
          }}
        >
          {/* Filter Tabs */}
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {[
              { id: 'all', label: 'Active Applications' },
              { id: 'pending', label: 'Needs Review', count: stats?.pending },
              { id: 'sent', label: 'In Flight', count: stats?.inFlight },
              { id: 'replied', label: 'Replies & Interviews', count: stats?.positiveReplies },
              { id: 'inactive', label: 'Archived', count: stats?.archived },
            ].map((tab) => (
              <button
                key={tab.id}
                onClick={() => setFilterTab(tab.id)}
                className={filterTab === tab.id ? 'btn-primary btn-sm' : 'btn-ghost btn-sm'}
                style={{ borderRadius: 'var(--radius-full)' }}
              >
                <span>{tab.label}</span>
                {tab.count != null && tab.count > 0 && (
                  <span
                    style={{
                      background: filterTab === tab.id ? 'rgba(255,255,255,0.25)' : 'var(--border)',
                      padding: '1px 6px',
                      borderRadius: 999,
                      fontSize: 11,
                    }}
                  >
                    {tab.count}
                  </span>
                )}
              </button>
            ))}
          </div>

          {/* Search Input */}
          <div style={{ position: 'relative', minWidth: 240 }}>
            <div
              style={{
                position: 'absolute',
                left: 10,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--text-muted)',
              }}
            >
              <Icon name="search" size={14} />
            </div>
            <input
              type="text"
              placeholder="Search company or recruiter…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{ paddingLeft: 32, height: 34, fontSize: 12.5 }}
            />
          </div>
        </div>

        {filterTab === 'all' && data && (
          <StatusCharts
            kind="active"
            rows={activeRows}
            total={data.rows.length}
            selected={chartStage}
            onSelect={(st) => setChartStage((cur) => (cur === st ? null : st))}
          />
        )}
        {filterTab === 'inactive' && data && (
          <StatusCharts
            kind="archived"
            rows={archivedRows}
            total={data.rows.length}
            selected={chartStage}
            onSelect={(st) => setChartStage((cur) => (cur === st ? null : st))}
          />
        )}

        {activeColFilters.length > 0 && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 6,
              padding: '10px 16px',
              borderBottom: '1px solid var(--border)',
              fontSize: 12.5,
            }}
          >
            <span style={{ color: 'var(--text-muted)' }}>Filtered by</span>
            {activeColFilters.map((f) => (
              <button
                key={f.key}
                type="button"
                className="btn-ghost btn-sm"
                onClick={() => setColFilters((cur) => ({ ...cur, [f.key]: EMPTY_COL_FILTERS[f.key] }))}
                title="Remove this filter"
                style={{
                  borderRadius: 'var(--radius-full)',
                  background: 'var(--primary-subtle)',
                  border: '1px solid var(--primary-border)',
                  color: 'var(--primary)',
                  padding: '2px 10px',
                }}
              >
                {f.label} ✕
              </button>
            ))}
            <button
              type="button"
              className="btn-ghost btn-sm"
              onClick={() => setColFilters(EMPTY_COL_FILTERS)}
              style={{ color: 'var(--text-muted)' }}
            >
              Clear all
            </button>
          </div>
        )}

        {/* Applications Data Table */}
        {!data ? (
          <div
            style={{
              padding: 40,
              textAlign: 'center',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 10,
            }}
          >
            <Icon name="refresh" size={24} className="spinner" color="var(--primary)" />
            <span style={{ color: 'var(--text-muted)' }}>Loading outreach applications…</span>
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left' }}>
              <thead>
                <tr style={{ background: '#fafbfc', borderBottom: '1px solid var(--border)' }}>
                  {TABLE_COLUMNS.map((col) => (
                    <ColumnHeader
                      key={col.key}
                      col={col}
                      sort={sort}
                      onSort={() =>
                        setSort((cur) =>
                          cur.key !== col.key
                            ? { key: col.key, dir: col.firstDir }
                            : cur.dir === col.firstDir
                              ? { key: col.key, dir: col.firstDir === 'asc' ? 'desc' : 'asc' }
                              : { key: null, dir: 'asc' }
                        )
                      }
                      filters={colFilters}
                      setFilters={setColFilters}
                      stageOptions={stageOptions}
                      open={openFilter === col.key}
                      onOpen={(o) => setOpenFilter(o ? col.key : null)}
                    />
                  ))}
                </tr>
              </thead>
              <tbody>
                {filteredRows.length === 0 ? (
                  <tr>
                    <td colSpan={6} style={{ padding: '40px 20px', textAlign: 'center' }}>
                      <div style={{ color: 'var(--text-muted)', fontSize: 14 }}>
                        <Icon name="inbox" size={32} color="#cbd5e1" />
                        <div style={{ marginTop: 8, fontWeight: 500 }}>
                          {activeColFilters.length
                            ? 'No applications match these column filters'
                            : debouncedSearch
                              ? `No applications matched "${debouncedSearch}"`
                              : 'No applications in this category yet'}
                        </div>
                        <div style={{ fontSize: 12, marginTop: 4 }}>
                          Add a new contact above to begin outreach.
                        </div>
                      </div>
                    </td>
                  </tr>
                ) : (
                  pagedRows.map((r) => (
                    <tr
                      key={r.application_id}
                      style={{
                        borderBottom: '1px solid var(--border)',
                        transition: 'background 0.15s ease',
                      }}
                      onMouseEnter={(e) => (e.currentTarget.style.background = '#fcfdfe')}
                      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
                    >
                      {/* Company */}
                      <td style={{ padding: '14px 16px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                          <div
                            style={{
                              width: 32,
                              height: 32,
                              borderRadius: 'var(--radius-sm)',
                              background: 'var(--bg-card-subtle)',
                              border: '1px solid var(--border)',
                              color: 'var(--text-secondary)',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              fontWeight: 700,
                              fontSize: 13,
                            }}
                          >
                            {r.company?.charAt(0).toUpperCase() || 'C'}
                          </div>
                          <div>
                            <div style={{ fontWeight: 600, color: 'var(--text-main)' }}>
                              {r.company}
                            </div>
                            {r.role && (
                              <div style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                                {r.role}
                              </div>
                            )}
                          </div>
                        </div>
                      </td>

                      {/* Contact */}
                      <td style={{ padding: '14px 16px' }}>
                        {r.contact_name && <div style={{ fontWeight: 500 }}>{r.contact_name}</div>}
                        <div
                          style={{
                            color: r.contact_name ? 'var(--text-muted)' : 'var(--text-secondary)',
                            fontSize: r.contact_name ? 12 : 13,
                          }}
                        >
                          {r.contact_email ? (
                            <a
                              href={`mailto:${r.contact_email}`}
                              style={{ color: 'inherit', textDecoration: 'none' }}
                            >
                              {r.contact_email}
                            </a>
                          ) : (
                            'No contact on file'
                          )}
                        </div>
                      </td>

                      {/* Stage */}
                      <td style={{ padding: '14px 16px' }}>
                        <StageBadge value={r.stage} />
                        {r.requeued && (
                          <div
                            title="This company is back in the outreach queue and will be contacted again"
                            style={{ color: 'var(--primary)', fontSize: 11.5, marginTop: 4, fontWeight: 600 }}
                          >
                            ↻ Re-queued
                          </div>
                        )}
                        {r.last_reply_class && (
                          <div
                            style={{
                              color: 'var(--text-secondary)',
                              fontSize: 11.5,
                              marginTop: 4,
                              display: 'flex',
                              alignItems: 'center',
                              gap: 4,
                            }}
                          >
                            <Icon name="inbox" size={12} color="var(--primary)" />
                            Reply: {r.last_reply_class.replace(/_/g, ' ')}
                          </div>
                        )}
                      </td>

                      {/* Last Activity */}
                      <td style={{ padding: '14px 16px', fontSize: 13, color: 'var(--text-secondary)' }}>
                        {fmtDate(r.last_contact_at || r.sent_at)}
                      </td>

                      {/* Silence Indicator */}
                      <td
                        style={{ padding: '14px 16px', fontSize: 13 }}
                        title="Business days without a reply. A follow-up is drafted after 5."
                      >
                        {r.business_days_silent == null ? (
                          <span style={{ color: 'var(--text-muted)' }}>—</span>
                        ) : (
                          <span
                            style={{
                              color:
                                r.business_days_silent >= 5
                                  ? 'var(--warning)'
                                  : 'var(--text-secondary)',
                              fontWeight: r.business_days_silent >= 5 ? 600 : 400,
                            }}
                          >
                            {r.business_days_silent === 0
                              ? 'Just sent'
                              : `${r.business_days_silent} business day${r.business_days_silent === 1 ? '' : 's'}`}
                          </span>
                        )}
                      </td>

                      {/* Pending Draft Action */}
                      <td style={{ padding: '14px 16px' }}>
                        {r.pending_drafts.length === 0 ? (
                          <span style={{ color: 'var(--text-muted)', fontSize: 13 }} title="Nothing to review">
                            —
                          </span>
                        ) : (
                          r.pending_drafts.map((d) => (
                            <button
                              key={d.id}
                              className="btn-primary btn-sm"
                              onClick={() => setReviewId(d.id)}
                              style={{ fontWeight: 600 }}
                            >
                              <Icon name="sparkles" size={13} />
                              Review {d.type}
                            </button>
                          ))
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}
        <Pagination
          page={currentPage}
          totalPages={totalPages}
          total={filteredRows.length}
          pageSize={pageSize}
          onPageSize={setPageSize}
          onChange={goToPage}
        />
      </section>

      {/* Next scheduled outreach run */}
      {queue && <NextRun queue={queue} />}

      {/* Open roles scored against the resume */}
      {data && <JobMatches />}

      {/* Target Companies Discovery Queue */}
      {data?.companies_without_application?.length > 0 && (
        <section
          style={{
            background: 'var(--bg-card)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-lg)',
            padding: 20,
            boxShadow: 'var(--shadow-sm)',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 16,
              paddingBottom: 12,
              borderBottom: '1px solid var(--border)',
              flexWrap: 'wrap',
              gap: 12,
            }}
          >
            <div>
              <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>
                Outreach Queue ({data.companies_without_application.length})
              </h2>
              <span style={{ color: 'var(--text-muted)', fontSize: 12.5 }}>
                Every company waiting for outreach, in drafting order. Use Draft to skip the wait.
              </span>
            </div>
            <div style={{ position: 'relative', minWidth: 220, flex: '0 1 260px' }}>
              <Icon
                name="search"
                size={14}
                color="var(--text-muted)"
                style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)' }}
              />
              <input
                value={queueSearch}
                onChange={(e) => setQueueSearch(e.target.value)}
                placeholder="Search the queue…"
                style={{ width: '100%', paddingLeft: 30 }}
              />
            </div>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))',
              gap: 12,
            }}
          >
            {visibleQueue.map((c) => (
              <div
                key={c.company_id}
                style={{
                  border: '1px solid var(--border)',
                  borderRadius: 'var(--radius-md)',
                  padding: 14,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  background: '#fafbfc',
                }}
              >
                <div>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>
                    {c.company}
                    {c.requeued && (
                      <span
                        title="Contacted before (rejected or bounced) and queued again"
                        style={{ color: 'var(--primary)', fontSize: 11.5, fontWeight: 600, marginLeft: 6 }}
                      >
                        ↻ Re-queued
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                    {c.contact_email ? (
                      <span style={{ color: 'var(--success)', fontWeight: 500 }}>
                        ✓ {c.contact_email}
                      </span>
                    ) : (
                      'Contact found at run time'
                    )}
                  </div>
                </div>

                <div>
                  {c.contact_email ? (
                    <button
                      className="btn-primary btn-sm"
                      disabled={!!busy}
                      onClick={() =>
                        run(`gen${c.company_id}`, () =>
                          api.generateDrafts([c.company_id])
                        )
                      }
                    >
                      {busy === `gen${c.company_id}` ? (
                        <Icon name="refresh" size={13} className="spinner" />
                      ) : (
                        <Icon name="sparkles" size={13} />
                      )}
                      Draft
                    </button>
                  ) : (
                    <button
                      className="btn-sm"
                      disabled={!!busy}
                      onClick={() =>
                        run(`disc${c.company_id}`, () =>
                          api.discover(c.company_id)
                        )
                      }
                    >
                      {busy === `disc${c.company_id}` ? (
                        <Icon name="refresh" size={13} className="spinner" />
                      ) : (
                        <Icon name="search" size={13} />
                      )}
                      Find Lead
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
          {filteredQueue.length > QUEUE_PREVIEW && !queueTerm && (
            <div style={{ textAlign: 'center', marginTop: 14 }}>
              <button className="btn-ghost btn-sm" onClick={() => setQueueExpanded((v) => !v)}>
                {queueExpanded ? 'Show less' : `Show all ${filteredQueue.length} companies`}
              </button>
            </div>
          )}
          {filteredQueue.length === 0 && (
            <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>No companies match “{debouncedQueueSearch}”.</div>
          )}
        </section>
      )}
    </div>
  )
}

function NextRun({ queue }) {
  const batch = (queue.next_up || []).slice(0, queue.per_day || 0)
  const when = queue.next_run
    ? new Date(queue.next_run).toLocaleString(undefined, {
        weekday: 'short',
        day: 'numeric',
        month: 'short',
        hour: 'numeric',
        minute: '2-digit',
      })
    : null
  const remaining = queue.counts?.queued ?? 0

  return (
    <section
      style={{
        background: 'var(--bg-card)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius-lg)',
        padding: 20,
        boxShadow: 'var(--shadow-sm)',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
          marginBottom: 16,
          paddingBottom: 12,
          borderBottom: '1px solid var(--border)',
        }}
      >
        <div>
          <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>
            Next Outreach Run ({batch.length})
          </h2>
          <span style={{ color: 'var(--text-muted)', fontSize: 12.5 }}>
            {queue.outreach_enabled
              ? `Drafts these companies${when ? ` on ${when}` : ''} for your review — nothing is sent without approval.`
              : 'Daily outreach is paused. These companies are next once it is turned back on.'}
          </span>
        </div>
        <span style={{ color: 'var(--text-muted)', fontSize: 12.5 }}>
          {remaining} in queue · {queue.per_day}/weekday
        </span>
      </div>

      {batch.length === 0 ? (
        <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>
          The queue is empty — add companies to keep outreach going.
        </div>
      ) : (
        <ol
          style={{
            margin: 0,
            paddingLeft: 0,
            listStyle: 'none',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
            gap: 10,
          }}
        >
          {batch.map((c, i) => (
            <li
              key={c.domain || c.company}
              style={{
                border: '1px solid var(--border)',
                borderRadius: 'var(--radius-md)',
                padding: 12,
                background: '#fafbfc',
                display: 'flex',
                gap: 10,
                alignItems: 'flex-start',
              }}
            >
              <span
                style={{
                  minWidth: 22,
                  height: 22,
                  borderRadius: 999,
                  background: 'var(--primary-subtle)',
                  color: 'var(--primary)',
                  fontSize: 12,
                  fontWeight: 700,
                  display: 'grid',
                  placeItems: 'center',
                }}
              >
                {i + 1}
              </span>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 600, fontSize: 14 }}>{c.company}</div>
                <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                  {c.domain} · {c.target_role || 'Backend role'}
                </div>
                <div style={{ fontSize: 12, marginTop: 2, overflowWrap: 'anywhere' }}>
                  {c.contact_email ? (
                    <span style={{ color: 'var(--success)', fontWeight: 500 }}>
                      ✓ {c.contact_email}
                    </span>
                  ) : (
                    <span style={{ color: 'var(--text-muted)' }}>Contact found at run time</span>
                  )}
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

// ---- Applications table: column sort + filters -------------------------

const EMPTY_COL_FILTERS = { company: '', contact: '', stages: [], activity: '', silence: '', action: '' }

const ACTIVITY_OPTIONS = [
  { value: 'today', label: 'Today', test: (days) => days < 1 },
  { value: '7d', label: 'Last 7 days', test: (days) => days < 7 },
  { value: '30d', label: 'Last 30 days', test: (days) => days < 30 },
  { value: 'older', label: 'Older than 30 days', test: (days) => days >= 30 },
]
const SILENCE_OPTIONS = [
  { value: 'none', label: 'Not waiting (—)', test: (d) => d == null },
  { value: '0-2', label: '0–2 business days', test: (d) => d != null && d <= 2 },
  { value: '3-5', label: '3–5 business days', test: (d) => d != null && d >= 3 && d <= 5 },
  { value: '6-9', label: '6–9 business days', test: (d) => d != null && d >= 6 && d <= 9 },
  { value: '10+', label: '10+ business days', test: (d) => d != null && d >= 10 },
]
const ACTION_OPTIONS = [
  { value: 'review', label: 'Needs review', test: (r) => r.pending_drafts.length > 0 },
  { value: 'none', label: 'Nothing to do', test: (r) => r.pending_drafts.length === 0 },
]
const STAGE_ORDER = Object.keys(STAGE_CONFIG).concat(['duplicate_suppressed'])

const activityDate = (r) => parseUtc(r.last_contact_at || r.sent_at)
const daysAgo = (d) => (Date.now() - d.getTime()) / 86_400_000

// firstDir: the direction the first click sorts by (newest / longest first for dates and silence).
const TABLE_COLUMNS = [
  { key: 'company', label: 'Company', firstDir: 'asc', value: (r) => (r.company || '').toLowerCase() },
  { key: 'contact', label: 'Contact Recruiter', firstDir: 'asc', value: (r) => (r.contact_name || r.contact_email || '').toLowerCase() },
  { key: 'stages', label: 'Pipeline Stage', firstDir: 'asc', value: (r) => STAGE_ORDER.indexOf(r.stage) },
  { key: 'activity', label: 'Last Activity', firstDir: 'desc', value: (r) => activityDate(r)?.getTime() ?? null },
  { key: 'silence', label: 'Silence', firstDir: 'desc', value: (r) => r.business_days_silent },
  { key: 'action', label: 'Action', firstDir: 'desc', value: (r) => r.pending_drafts.length },
]

function applyColFilters(rows, f) {
  const company = f.company.toLowerCase().trim()
  const contact = f.contact.toLowerCase().trim()
  const activity = ACTIVITY_OPTIONS.find((o) => o.value === f.activity)
  const silence = SILENCE_OPTIONS.find((o) => o.value === f.silence)
  const action = ACTION_OPTIONS.find((o) => o.value === f.action)
  return rows.filter((r) => {
    if (company && !`${r.company} ${r.role || ''}`.toLowerCase().includes(company)) return false
    if (contact && !`${r.contact_name || ''} ${r.contact_email || ''}`.toLowerCase().includes(contact)) return false
    if (f.stages.length && !f.stages.includes(r.stage)) return false
    if (activity) {
      const d = activityDate(r)
      if (!d || !activity.test(daysAgo(d))) return false
    }
    if (silence && !silence.test(r.business_days_silent)) return false
    if (action && !action.test(r)) return false
    return true
  })
}

function sortRows(rows, { key, dir }) {
  const col = TABLE_COLUMNS.find((c) => c.key === key)
  if (!col) return rows
  const sign = dir === 'asc' ? 1 : -1
  return [...rows].sort((a, b) => {
    const va = col.value(a)
    const vb = col.value(b)
    if (va == null && vb == null) return 0
    if (va == null) return 1 // blanks always last
    if (vb == null) return -1
    return va < vb ? -sign : va > vb ? sign : 0
  })
}

const stageLabel = (st) => STAGE_CONFIG[st]?.label || st.replace(/_/g, ' ')

function describeColFilters(f) {
  const out = []
  if (f.company.trim()) out.push({ key: 'company', label: `Company: “${f.company.trim()}”` })
  if (f.contact.trim()) out.push({ key: 'contact', label: `Contact: “${f.contact.trim()}”` })
  if (f.stages.length) out.push({ key: 'stages', label: `Stage: ${f.stages.map(stageLabel).join(', ')}` })
  const pick = (opts, v) => opts.find((o) => o.value === v)?.label
  if (f.activity) out.push({ key: 'activity', label: `Last activity: ${pick(ACTIVITY_OPTIONS, f.activity)}` })
  if (f.silence) out.push({ key: 'silence', label: `Silence: ${pick(SILENCE_OPTIONS, f.silence)}` })
  if (f.action) out.push({ key: 'action', label: `Action: ${pick(ACTION_OPTIONS, f.action)}` })
  return out
}

function isColFiltered(f, key) {
  return Array.isArray(f[key]) ? f[key].length > 0 : Boolean(String(f[key]).trim())
}

// Header cell: click the label to sort; the funnel opens that column's filter.
function ColumnHeader({ col, sort, onSort, filters, setFilters, stageOptions, open, onOpen }) {
  const ref = useRef(null)
  const [pos, setPos] = useState(null) // menu position; fixed so the table's scroll box can't clip it
  const filtered = isColFiltered(filters, col.key)
  const sorted = sort.key === col.key

  const toggle = () => {
    if (!open && ref.current) {
      const r = ref.current.getBoundingClientRect()
      setPos({ top: r.bottom + 4, left: Math.max(8, Math.min(r.left, window.innerWidth - 228)) })
    }
    onOpen(!open)
  }

  useEffect(() => {
    if (!open) return
    const close = () => onOpen(false)
    const onDown = (e) => ref.current && !ref.current.contains(e.target) && close()
    const onKey = (e) => e.key === 'Escape' && close()
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [open, onOpen])

  const set = (v) => setFilters((cur) => ({ ...cur, [col.key]: v }))
  const radio = (opts) => (
    <div style={{ display: 'grid', gap: 2 }}>
      {[{ value: '', label: 'Any' }, ...opts].map((o) => (
        <label key={o.value} className="colfilter-option">
          <input type="radio" name={`f-${col.key}`} checked={filters[col.key] === o.value} onChange={() => set(o.value)} />
          {o.label}
        </label>
      ))}
    </div>
  )

  let body
  if (col.key === 'company' || col.key === 'contact')
    body = (
      <input
        type="text"
        autoFocus
        value={filters[col.key]}
        onChange={(e) => set(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && onOpen(false)}
        placeholder={col.key === 'company' ? 'Company or role contains…' : 'Name or email contains…'}
        style={{ height: 32, fontSize: 12.5 }}
      />
    )
  else if (col.key === 'stages')
    body = (
      <div style={{ display: 'grid', gap: 2 }}>
        {stageOptions.length === 0 && <span style={{ color: 'var(--text-muted)' }}>No stages in this tab</span>}
        {stageOptions.map((st) => (
          <label key={st} className="colfilter-option">
            <input
              type="checkbox"
              checked={filters.stages.includes(st)}
              onChange={(e) => set(e.target.checked ? [...filters.stages, st] : filters.stages.filter((x) => x !== st))}
            />
            {stageLabel(st)}
          </label>
        ))}
      </div>
    )
  else if (col.key === 'activity') body = radio(ACTIVITY_OPTIONS)
  else if (col.key === 'silence') body = radio(SILENCE_OPTIONS)
  else body = radio(ACTION_OPTIONS)

  const arrow = sorted ? (sort.dir === 'asc' ? '↑' : '↓') : ''
  return (
    <th
      aria-sort={sorted ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
      style={{
        padding: '8px 10px 8px 16px',
        fontSize: 12,
        color: 'var(--text-muted)',
        fontWeight: 600,
        textTransform: 'uppercase',
        letterSpacing: '0.04em',
        position: 'relative',
        whiteSpace: 'nowrap',
      }}
    >
      <div ref={ref} style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}>
        <button type="button" className="colhead-btn" onClick={onSort} title={`Sort by ${col.label}`} style={{ color: sorted ? 'var(--text-main)' : undefined }}>
          {col.label}
          <span style={{ width: 10, display: 'inline-block', color: 'var(--primary)' }}>{arrow}</span>
        </button>
        <button
          type="button"
          className="colhead-btn"
          aria-label={`Filter ${col.label}`}
          aria-expanded={open}
          title={`Filter ${col.label}`}
          onClick={toggle}
          style={{
            padding: 4,
            color: filtered ? 'var(--primary)' : undefined,
            background: filtered || open ? 'var(--primary-subtle)' : undefined,
          }}
        >
          <Icon name="filter" size={12} />
        </button>
        {open && pos && (
          <div
            role="dialog"
            aria-label={`Filter ${col.label}`}
            style={{
              position: 'fixed',
              top: pos.top,
              left: pos.left,
              zIndex: 30,
              width: 220,
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-md)',
              boxShadow: 'var(--shadow-lg)',
              padding: 12,
              textTransform: 'none',
              letterSpacing: 'normal',
              fontWeight: 400,
              fontSize: 13,
              color: 'var(--text-main)',
              whiteSpace: 'normal',
              display: 'grid',
              gap: 10,
            }}
          >
            {body}
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <button type="button" className="btn-ghost btn-sm" disabled={!filtered} onClick={() => set(EMPTY_COL_FILTERS[col.key])}>
                Clear
              </button>
              <button type="button" className="btn-primary btn-sm" onClick={() => onOpen(false)}>
                Done
              </button>
            </div>
          </div>
        )}
      </div>
    </th>
  )
}

// "Showing 21–40 of 87" plus Prev / page numbers / Next.
function Pagination({ page, totalPages, total, pageSize, onPageSize, onChange }) {
  if (total === 0) return null
  const from = (page - 1) * pageSize + 1
  const to = Math.min(page * pageSize, total)

  // 1 … 4 5 6 … 12: first, last, and neighbours of the current page.
  const pages = []
  for (let n = 1; n <= totalPages; n++) {
    if (n === 1 || n === totalPages || Math.abs(n - page) <= 1) pages.push(n)
    else if (pages[pages.length - 1] !== '…') pages.push('…')
  }

  return (
    <nav
      aria-label="Applications pages"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: 10,
        padding: '12px 16px',
        borderTop: '1px solid var(--border)',
        fontSize: 13,
        color: 'var(--text-muted)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <span style={{ whiteSpace: 'nowrap' }}>
          Showing <strong style={{ color: 'var(--text-main)' }}>{from}–{to}</strong> of{' '}
          <strong style={{ color: 'var(--text-main)' }}>{total}</strong>
        </span>
        <select
          value={pageSize}
          onChange={(e) => onPageSize(Number(e.target.value))}
          aria-label="Rows per page"
          title="Rows per page"
          style={{
            width: 'auto',
            flex: '0 0 auto',
            height: 30,
            padding: '0 26px 0 10px',
            borderRadius: 6,
            color: 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          {PAGE_SIZES.map((n) => (
            <option key={n} value={n}>
              {n} / page
            </option>
          ))}
        </select>
      </div>
      {totalPages > 1 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginLeft: 'auto' }}>
          <button
            className="btn-ghost btn-sm"
            disabled={page === 1}
            onClick={() => onChange(page - 1)}
            aria-label="Previous page"
            style={{ height: 30 }}
          >
            ‹ Prev
          </button>
          {pages.map((n, i) =>
            n === '…' ? (
              <span key={`gap${i}`} style={{ padding: '0 4px' }}>
                …
              </span>
            ) : (
              <button
                key={n}
                className={n === page ? 'btn-primary btn-sm' : 'btn-ghost btn-sm'}
                onClick={() => onChange(n)}
                aria-current={n === page ? 'page' : undefined}
                style={{ minWidth: 30, height: 30, padding: '0 8px', justifyContent: 'center' }}
              >
                {n}
              </button>
            )
          )}
          <button
            className="btn-ghost btn-sm"
            disabled={page === totalPages}
            onClick={() => onChange(page + 1)}
            aria-label="Next page"
            style={{ height: 30 }}
          >
            Next ›
          </button>
        </div>
      )}
    </nav>
  )
}

// Status charts for the Active and Archived tabs. Each status gets its own
// colour (distinct from the badge reds, so bounces and rejections can be told
// apart when stacked).
const CHART_KINDS = {
  active: {
    series: [
      { stage: 'draft', label: 'Draft', color: '#94a3b8' },
      { stage: 'pending_approval', label: 'Pending Review', color: '#f59e0b' },
      { stage: 'sent', label: 'In Flight', color: '#3b82f6' },
      { stage: 'recruiter_reply', label: 'Recruiter Replied', color: '#22c55e' },
      { stage: 'interview_request', label: 'Interview Request', color: '#15803d' },
    ],
    summary: (n, total) => `${n} of ${total} applications still open`,
    timeTitle: 'Sent per day',
    timeVerb: 'sent',
    dateOf: (r) => r.sent_at,
    empty: 'No active applications yet. Approved and sent emails will be charted here.',
  },
  archived: {
    series: [
      { stage: 'bounced', label: 'Email Bounced', color: '#f59e0b' },
      { stage: 'rejection', label: 'Not Moving Forward', color: '#dc2626' },
      { stage: 'ghosted_dead', label: 'Ghosted / Closed', color: '#94a3b8' },
      { stage: 'duplicate_suppressed', label: 'Duplicate', color: '#8b5cf6' },
    ],
    summary: (n, total) => `${n} of ${total} applications closed (${Math.round((n / Math.max(1, total)) * 100)}%)`,
    timeTitle: 'Closed per day',
    timeVerb: 'closed',
    dateOf: (r) => r.last_contact_at || r.sent_at,
    empty: 'Nothing archived yet. Bounced, rejected and ghosted applications will be charted here.',
  },
}
const CHART_DAYS = 14

// Sent applications waiting on a reply, by business days of silence.
const SILENCE_BUCKETS = [
  { label: '0–2 days', test: (d) => d <= 2 },
  { label: '3–5 days', test: (d) => d >= 3 && d <= 5 },
  { label: '6–9 days', test: (d) => d >= 6 && d <= 9 },
  { label: '10+ days', test: (d) => d >= 10 },
]

// API timestamps are naive UTC; read them as UTC.
const parseUtc = (s) => (s ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z') : null)
const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`

function StatusCharts({ kind, rows, total, selected, onSelect }) {
  const [hoverDay, setHoverDay] = useState(null)
  const { series, summary, timeTitle, timeVerb, dateOf, empty } = CHART_KINDS[kind]

  const counts = Object.fromEntries(series.map((s) => [s.stage, 0]))
  rows.forEach((r) => (counts[r.stage] = (counts[r.stage] || 0) + 1))
  const count = rows.length
  const maxCount = Math.max(1, ...Object.values(counts))

  // Closed per day over the last two weeks, by date of last contact.
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const days = Array.from({ length: CHART_DAYS }, (_, i) => {
    const d = new Date(today)
    d.setDate(d.getDate() - (CHART_DAYS - 1 - i))
    return { date: d, key: dayKey(d), byStage: {}, total: 0 }
  })
  const byKey = Object.fromEntries(days.map((d) => [d.key, d]))
  rows.forEach((r) => {
    const d = parseUtc(dateOf(r))
    const bucket = d && byKey[dayKey(d)]
    if (!bucket) return
    bucket.byStage[r.stage] = (bucket.byStage[r.stage] || 0) + 1
    bucket.total += 1
  })
  const maxDay = Math.max(1, ...days.map((d) => d.total))
  const inWindow = days.reduce((n, d) => n + d.total, 0)
  const fmtDay = (d) => d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
  const waiting = rows.filter((r) => r.stage === 'sent' && r.business_days_silent != null)
  const silence = SILENCE_BUCKETS.map((b) => ({ ...b, n: waiting.filter((r) => b.test(r.business_days_silent)).length }))
  const maxSilence = Math.max(1, ...silence.map((b) => b.n))

  const card = {
    background: 'var(--bg-card)',
    border: '1px solid var(--border)',
    borderRadius: 'var(--radius-md)',
    padding: 16,
    minWidth: 0,
  }
  const title = { margin: 0, fontSize: 13, fontWeight: 600, color: 'var(--text-main)' }
  const sub = { margin: '2px 0 14px', fontSize: 12, color: 'var(--text-muted)' }

  if (count === 0)
    return (
      <div style={{ padding: '16px 20px', borderBottom: '1px solid var(--border)', color: 'var(--text-muted)', fontSize: 13 }}>
        {empty}
      </div>
    )

  return (
    <div
      style={{
        padding: 16,
        borderBottom: '1px solid var(--border)',
        background: 'var(--bg-main)',
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))',
        gap: 16,
      }}
    >
      {/* By status */}
      <section style={card} aria-label={`${kind} applications by status`}>
        <h3 style={title}>By status</h3>
        <p style={sub}>
          {summary(count, total)}. Click a status to filter the table.
        </p>
        <div style={{ display: 'grid', gap: 10 }}>
          {series.map((s) => {
            const n = counts[s.stage] || 0
            const active = selected === s.stage
            const dimmed = selected && !active
            return (
              <button
                key={s.stage}
                type="button"
                onClick={() => onSelect(s.stage)}
                disabled={n === 0}
                aria-pressed={active}
                title={n ? `Show only ${s.label}` : undefined}
                style={{
                  display: 'grid',
                  gridTemplateColumns: '150px 1fr 64px',
                  alignItems: 'center',
                  gap: 10,
                  width: '100%',
                  padding: '4px 6px',
                  margin: '-4px -6px',
                  border: 'none',
                  boxShadow: 'none',
                  borderRadius: 6,
                  background: active ? 'var(--bg-hover)' : 'transparent',
                  cursor: n ? 'pointer' : 'default',
                  opacity: dimmed ? 0.45 : 1,
                  textAlign: 'left',
                  font: 'inherit',
                }}
              >
                <span style={{ fontSize: 12.5, color: 'var(--text-secondary)', display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ width: 8, height: 8, borderRadius: 2, background: s.color, flexShrink: 0 }} />
                  {s.label}
                </span>
                <span style={{ height: 14, background: 'var(--bg-card-subtle)', borderRadius: 4, overflow: 'hidden' }}>
                  <span
                    style={{
                      display: 'block',
                      height: '100%',
                      width: `${(n / maxCount) * 100}%`,
                      minWidth: n ? 3 : 0,
                      background: s.color,
                      borderRadius: '0 4px 4px 0',
                      transition: 'width 300ms ease',
                    }}
                  />
                </span>
                <span style={{ fontSize: 12.5, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                  <strong style={{ color: 'var(--text-main)' }}>{n}</strong>
                  <span style={{ color: 'var(--text-muted)' }}> · {Math.round((n / count) * 100)}%</span>
                </span>
              </button>
            )
          })}
        </div>
      </section>

      {/* Over time */}
      <section style={card} aria-label={`${kind} applications per day`}>
        <h3 style={title}>{timeTitle}</h3>
        <p style={sub}>
          {hoverDay != null && days[hoverDay].total > 0
            ? `${fmtDay(days[hoverDay].date)}: ` +
              series.filter((s) => days[hoverDay].byStage[s.stage])
                .map((s) => `${days[hoverDay].byStage[s.stage]} ${s.label.toLowerCase()}`)
                .join(', ')
            : `Last ${CHART_DAYS} days · ${inWindow} ${timeVerb}`}
        </p>
        <div style={{ display: 'flex', alignItems: 'flex-end', gap: 4, height: 110 }} onMouseLeave={() => setHoverDay(null)}>
          {days.map((d, i) => (
            <div
              key={d.key}
              onMouseEnter={() => setHoverDay(i)}
              title={`${fmtDay(d.date)}: ${d.total} ${timeVerb}`}
              style={{ flex: 1, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'flex-end', gap: 2, cursor: 'default' }}
            >
              {d.total > 0 && (
                <span style={{ fontSize: 10.5, textAlign: 'center', color: 'var(--text-muted)', fontVariantNumeric: 'tabular-nums' }}>
                  {d.total}
                </span>
              )}
              <div
                style={{
                  height: `${(d.total / maxDay) * 80}%`,
                  minHeight: d.total ? 3 : 1,
                  display: 'flex',
                  flexDirection: 'column-reverse',
                  borderRadius: '3px 3px 0 0',
                  overflow: 'hidden',
                  background: d.total ? 'transparent' : 'var(--border)',
                  opacity: hoverDay != null && hoverDay !== i ? 0.5 : 1,
                }}
              >
                {series.map((s) =>
                  d.byStage[s.stage] ? (
                    <div
                      key={s.stage}
                      style={{
                        flex: d.byStage[s.stage],
                        background: s.color,
                        opacity: selected && selected !== s.stage ? 0.3 : 1,
                        borderTop: '1px solid var(--bg-card)',
                      }}
                    />
                  ) : null
                )}
              </div>
            </div>
          ))}
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 6, fontSize: 11, color: 'var(--text-muted)' }}>
          <span>{fmtDay(days[0].date)}</span>
          <span>Today</span>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 12px', marginTop: 10, fontSize: 11.5, color: 'var(--text-secondary)' }}>
          {series.filter((s) => counts[s.stage]).map((s) => (
            <span key={s.stage} style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
              <span style={{ width: 8, height: 8, borderRadius: 2, background: s.color }} />
              {s.label}
            </span>
          ))}
        </div>
      </section>

      {kind === 'active' && waiting.length > 0 && (
        <section style={card} aria-label="Sent applications waiting for a reply">
          <h3 style={title}>Waiting for a reply</h3>
          <p style={sub}>{waiting.length} in flight, by business days since the last email</p>
          <div style={{ display: 'grid', gap: 10 }}>
            {silence.map((b) => (
              <div key={b.label} style={{ display: 'grid', gridTemplateColumns: '70px 1fr 28px', alignItems: 'center', gap: 10 }}>
                <span style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>{b.label}</span>
                <span style={{ height: 14, background: 'var(--bg-card-subtle)', borderRadius: 4, overflow: 'hidden' }}>
                  <span
                    style={{
                      display: 'block',
                      height: '100%',
                      width: `${(b.n / maxSilence) * 100}%`,
                      minWidth: b.n ? 3 : 0,
                      background: '#3b82f6',
                      borderRadius: '0 4px 4px 0',
                      transition: 'width 300ms ease',
                    }}
                  />
                </span>
                <strong style={{ fontSize: 12.5, textAlign: 'right', color: 'var(--text-main)', fontVariantNumeric: 'tabular-nums' }}>
                  {b.n}
                </strong>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
