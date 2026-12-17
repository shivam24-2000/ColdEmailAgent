import { useEffect, useState } from 'react'
import { api } from './api'

const KIND_LABEL = { core: 'Core', must: 'Required', nice: 'Nice to have', soft: 'Personal (not scored)' }
const STATUS = {
  met: { mark: '✓', label: 'Met', color: 'var(--success)' },
  partial: { mark: '~', label: 'Partly', color: 'var(--warning)' },
  missing: { mark: '✗', label: 'Missing', color: 'var(--danger)' },
}
const ORDER = ['core', 'must', 'nice', 'soft']
const PAGE = 10

export function ScoreBadge({ match }) {
  const tone = match.fits ? 'success' : 'warning'
  return (
    <span
      className="badge"
      title={`Jobs need ${match.min_score} or more to be used in an email`}
      style={{
        background: `var(--${tone}-subtle)`,
        color: `var(--${tone})`,
        border: `1px solid var(--${tone}-border)`,
        fontWeight: 700,
        whiteSpace: 'nowrap',
      }}
    >
      {match.score}/100
    </span>
  )
}

export function MatchDetails({ match }) {
  const reqs = [...match.requirements].sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind))
  const yearsOk = match.min_years == null || match.min_years <= match.candidate_years
  return (
    <div style={{ fontSize: 13 }}>
      <p style={{ margin: '0 0 10px', color: 'var(--text-secondary)' }}>{match.summary}</p>
      <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 8 }}>
        {match.min_years != null && (
          <li>
            <strong style={{ color: yearsOk ? 'var(--success)' : 'var(--danger)' }}>
              {yearsOk ? '✓' : '✗'}
            </strong>{' '}
            {match.min_years}+ years of experience{' '}
            <span style={{ color: 'var(--text-muted)' }}>· you have {match.candidate_years}+</span>
          </li>
        )}
        {reqs.map((r, i) => {
          const s = STATUS[r.status]
          return (
            <li key={i}>
              {r.kind === 'soft' ? (
                <span style={{ color: 'var(--text-muted)' }}>·</span>
              ) : (
                <strong style={{ color: s.color }} aria-label={s.label}>{s.mark}</strong>
              )}{' '}
              {r.text}{' '}
              <span style={{ color: 'var(--text-muted)' }}>· {KIND_LABEL[r.kind]}</span>
              {r.evidence && r.kind !== 'soft' && (
                <div style={{ color: 'var(--text-muted)', fontSize: 12, paddingLeft: 16, overflowWrap: 'anywhere' }}>
                  Your resume: “{r.evidence}”
                </div>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export default function JobMatches() {
  const [jobs, setJobs] = useState(null)
  const [error, setError] = useState(null)
  const [openUrl, setOpenUrl] = useState(null)
  const [showAll, setShowAll] = useState(false)
  const [limit, setLimit] = useState(PAGE)

  useEffect(() => {
    api.jobMatches().then(setJobs).catch((e) => setError(e.message))
  }, [])

  if (!jobs && !error) return null
  const fits = (jobs || []).filter((j) => j.fits)
  const list = showAll ? jobs || [] : fits
  const min = jobs?.[0]?.min_score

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
          display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap',
          gap: 8, marginBottom: 8, paddingBottom: 12, borderBottom: '1px solid var(--border)',
        }}
      >
        <div>
          <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>Job Matches ({fits.length})</h2>
          <span style={{ color: 'var(--text-muted)', fontSize: 12.5 }}>
            Every requirement in the full job description, compared with your resume.
            {min != null && ` Only jobs scoring ${min} or more are used in emails.`}
          </span>
        </div>
        {jobs?.length > fits.length && (
          <button className="btn-ghost btn-sm" onClick={() => { setShowAll(!showAll); setLimit(PAGE) }}>
            {showAll ? 'Show good matches only' : `Show all ${jobs.length} checked`}
          </button>
        )}
      </div>

      {error && <div style={{ color: 'var(--danger)', fontSize: 13 }}>Couldn’t load job matches: {error}</div>}
      {jobs && list.length === 0 && (
        <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>
          {jobs.length ? 'No open job scores high enough right now.' : 'No job descriptions have been checked yet.'}
        </div>
      )}

      {list.slice(0, limit).map((j) => {
        const open = openUrl === j.url
        return (
          <div key={j.url} style={{ borderBottom: '1px solid var(--border)', padding: '10px 0' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <ScoreBadge match={j} />
              <div style={{ flex: '1 1 260px', minWidth: 0 }}>
                <div style={{ fontWeight: 600, fontSize: 14, overflowWrap: 'anywhere' }}>{j.title}</div>
                <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  {j.company}{j.location ? ` · ${j.location}` : ''}{j.emailed ? ' · already emailed' : ''}
                </div>
              </div>
              <button
                className="btn-ghost btn-sm"
                aria-expanded={open}
                onClick={() => setOpenUrl(open ? null : j.url)}
              >
                {open ? 'Hide' : 'Why this score'}
              </button>
              <a href={j.url} target="_blank" rel="noreferrer" style={{ fontSize: 13, fontWeight: 600, color: 'var(--primary)' }}>
                View job
              </a>
            </div>
            {open && <div style={{ padding: '12px 0 4px' }}><MatchDetails match={j} /></div>}
          </div>
        )
      })}
      {list.length > limit && (
        <button className="btn-ghost btn-sm" style={{ marginTop: 10 }} onClick={() => setLimit(limit + PAGE)}>
          Show more ({list.length - limit})
        </button>
      )}
    </section>
  )
}
