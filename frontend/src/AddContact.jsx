import { useState } from 'react'
import { api } from './api'
import { Icon } from './Icons'

const BLANK = {
  company_name: '',
  domain: '',
  contact_name: '',
  email: '',
  title: '',
  target_role: '',
}

export default function AddContact({ onDrafted }) {
  const [open, setOpen] = useState(false)
  const [f, setF] = useState(BLANK)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [done, setDone] = useState(null)
  const [sendNow, setSendNow] = useState(false)

  const set = (k) => (e) => {
    const val = e.target.value
    const next = { ...f, [k]: val }

    // Auto-extract domain and company name hint if email is entered
    if (k === 'email' && val.includes('@') && !f.domain) {
      const parts = val.split('@')[1]
      if (parts && parts.includes('.')) {
        next.domain = parts.toLowerCase()
        if (!f.company_name) {
          const base = parts.split('.')[0]
          next.company_name = base.charAt(0).toUpperCase() + base.slice(1)
        }
      }
    }
    setF(next)
  }

  const ready = f.email.includes('@') && (sendNow || (f.company_name.trim() && f.contact_name.trim()))

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setDone(null)

    try {
      const payload = {
        ...f,
        domain: f.domain ? f.domain.trim() : null,
        title: f.title ? f.title.trim() : null,
        target_role: f.target_role ? f.target_role.trim() : null,
        contact_name: f.contact_name ? f.contact_name.trim() : null,
        company_name: f.company_name ? f.company_name.trim() : null,
      }

      if (sendNow) {
        const res = await api.quickSend({ ...payload, send_now: true })
        setDone({ sent: true, to: res.to })
      } else {
        const draft = await api.manualContact(payload)
        setDone({ id: draft.id, company: f.company_name })
      }

      setF(BLANK)
      onDrafted?.()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  if (!open) {
    return (
      <div style={{ marginBottom: 20 }}>
        <button
          className="btn-primary"
          onClick={() => { setOpen(true); setDone(null); setError(null) }}
          style={{ padding: '8px 16px', fontWeight: 600 }}
        >
          <Icon name="plus" size={15} /> Add Custom Lead & Draft
        </button>
      </div>
    )
  }

  return (
    <section style={{
      background: 'var(--bg-card)', border: '1px solid var(--border)',
      borderRadius: 'var(--radius-lg)', padding: 20, marginBottom: 24,
      boxShadow: 'var(--shadow-md)',
    }}>
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        marginBottom: 16, paddingBottom: 12, borderBottom: '1px solid var(--border)',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <div style={{
            width: 28, height: 28, borderRadius: 'var(--radius-sm)', background: 'var(--primary-subtle)',
            color: 'var(--primary)', display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}>
            <Icon name="user" size={16} />
          </div>
          <div>
            <h3 style={{ margin: 0, fontSize: 15, fontWeight: 700 }}>Add Outreach Lead</h3>
            <span style={{ color: 'var(--text-muted)', fontSize: 12 }}>
              Manually source a recruiter or engineer and immediately generate an AI draft
            </span>
          </div>
        </div>
        <button
          className="btn-ghost btn-sm"
          onClick={() => { setOpen(false); setDone(null) }}
        >
          ✕ Close
        </button>
      </div>

      {error && (
        <div style={{
          background: 'var(--danger-subtle)', color: 'var(--danger)', border: '1px solid var(--danger-border)',
          borderRadius: 'var(--radius-md)', padding: '10px 14px', marginBottom: 14, fontSize: 13,
          display: 'flex', alignItems: 'center', gap: 8,
        }}>
          <Icon name="alert" size={16} />
          <span>{error}</span>
        </div>
      )}

      {done && (
        <div style={{
          background: 'var(--success-subtle)', color: 'var(--success)', border: '1px solid var(--success-border)',
          borderRadius: 'var(--radius-md)', padding: '10px 14px', marginBottom: 14, fontSize: 13,
          display: 'flex', alignItems: 'center', gap: 8,
        }}>
          <Icon name="checkCircle" size={16} />
          <span>
            {done.sent
              ? `Outreach dispatched directly to ${done.to}!`
              : `Draft created for ${done.company || 'contact'}! Ready for your review in the table below.`}
          </span>
        </div>
      )}

      <form onSubmit={submit} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{
          display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 12,
        }}>
          <Field
            label="Company Name *"
            value={f.company_name}
            onChange={set('company_name')}
            placeholder="e.g. Stripe, OpenAI"
            required={!sendNow}
          />
          <Field
            label="Company Domain"
            value={f.domain}
            onChange={set('domain')}
            placeholder="e.g. stripe.com"
          />
          <Field
            label="Contact Full Name *"
            value={f.contact_name}
            onChange={set('contact_name')}
            placeholder="e.g. Alex Morgan"
            required={!sendNow}
          />
          <Field
            label="Contact Email Address *"
            value={f.email}
            type="email"
            onChange={set('email')}
            placeholder="e.g. alex@stripe.com"
            required
          />
          <Field
            label="Contact's Job Title"
            value={f.title}
            onChange={set('title')}
            placeholder="e.g. Engineering Manager, Tech Recruiter"
          />
          <Field
            label="Your Target Role"
            value={f.target_role}
            onChange={set('target_role')}
            placeholder="e.g. Software Engineer, Backend"
          />
        </div>

        <div style={{
          background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)', padding: '10px 14px',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10,
        }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontSize: 13 }}>
            <input
              type="checkbox"
              checked={sendNow}
              onChange={(e) => setSendNow(e.target.checked)}
              style={{ width: 'auto', margin: 0 }}
            />
            <span>
              <strong>Quick Send Mode:</strong> Dispatch immediately (bypasses draft review; best for generic role inboxes like careers@)
            </span>
          </label>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 10, marginTop: 4 }}>
          <button
            type="button"
            className="btn-ghost"
            onClick={() => { setOpen(false); setDone(null) }}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="btn-primary"
            disabled={!ready || busy}
          >
            {busy ? (
              <><Icon name="refresh" size={14} className="spinner" /> Generating…</>
            ) : sendNow ? (
              <><Icon name="send" size={14} /> Send Immediately</>
            ) : (
              <><Icon name="sparkles" size={14} /> Generate AI Draft</>
            )}
          </button>
        </div>
      </form>
    </section>
  )
}

function Field({ label, ...props }) {
  return (
    <label style={{ display: 'block' }}>
      <div style={{
        fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', marginBottom: 4,
        display: 'flex', alignItems: 'center', gap: 4,
      }}>
        {label}
      </div>
      <input {...props} />
    </label>
  )
}
