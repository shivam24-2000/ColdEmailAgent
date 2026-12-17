import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import { Icon } from './Icons'
import { MatchDetails, ScoreBadge } from './JobMatches'

export default function DraftReview({ draftId, onClose }) {
  const [draft, setDraft] = useState(null)
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState('')
  const [activeTab, setActiveTab] = useState('edit') // 'edit' | 'preview'
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(null)
  const [sent, setSent] = useState(null)
  const [match, setMatch] = useState(null) // the linked job compared with the resume

  useEffect(() => {
    api.getDraft(draftId)
      .then((d) => {
        setDraft(d)
        setSubject(d.subject)
        setBody(d.body)
      })
      .catch((e) => setError(e.message))
    api.draftMatch(draftId).then(setMatch).catch(() => {}) // extra info only
  }, [draftId])

  const dirty = draft && (subject !== draft.subject || body !== draft.body)
  const attachments = draft?.attachment_paths ? JSON.parse(draft.attachment_paths) : []
  const wordCount = body.trim() ? body.trim().split(/\s+/).length : 0
  const readTimeSec = Math.max(1, Math.round((wordCount / 200) * 60))

  async function save() {
    setBusy('save')
    setError(null)
    try {
      const d = await api.editDraft(draftId, { subject, body })
      setDraft(d)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(null)
    }
  }

  const approve = useCallback(async () => {
    setBusy('approve')
    setError(null)
    try {
      if (dirty) await api.editDraft(draftId, { subject, body })
      const res = await api.approveDraft(draftId)
      setSent(res)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(null)
    }
  }, [draftId, dirty, subject, body])

  // Keyboard shortcuts (Esc to close, Cmd+Enter to approve)
  useEffect(() => {
    function handleKeyDown(e) {
      if (e.key === 'Escape' && !busy) {
        onClose()
      } else if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        if (!busy && !sent) approve()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [busy, sent, approve, onClose])

  async function reject() {
    if (!window.confirm('Are you sure you want to discard this draft?')) return
    setBusy('reject')
    setError(null)
    try {
      await api.rejectDraft(draftId)
      onClose()
    } catch (e) {
      setError(e.message)
      setBusy(null)
    }
  }

  if (!draft && !error) {
    return (
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        height: '60vh', flexDirection: 'column', gap: 12,
      }}>
        <Icon name="refresh" size={24} className="spinner" color="var(--primary)" />
        <span style={{ color: 'var(--text-muted)' }}>Loading draft details…</span>
      </div>
    )
  }

  return (
    <div style={{ maxWidth: 860, margin: '0 auto', padding: '24px 16px' }}>
      {/* Top Breadcrumb Navigation */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        marginBottom: 20,
      }}>
        <button className="btn-ghost" onClick={onClose} style={{ padding: '6px 10px' }}>
          <Icon name="arrowLeft" size={15} /> Back to Pipeline
        </button>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <span style={{
            fontSize: 12, color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: 5,
          }}>
            <Icon name="clock" size={13} /> {wordCount} words (~{readTimeSec}s read)
          </span>
          <span className="badge" style={{
            background: 'var(--warning-subtle)', color: 'var(--warning)',
            border: '1px solid var(--warning-border)', textTransform: 'capitalize',
          }}>
            <Icon name="sparkles" size={12} /> {draft?.type || 'Draft'}
          </span>
        </div>
      </div>

      {error && (
        <div style={{
          background: 'var(--danger-subtle)', color: 'var(--danger)', border: '1px solid var(--danger-border)',
          borderRadius: 'var(--radius-md)', padding: '12px 16px', marginBottom: 16,
          display: 'flex', alignItems: 'center', gap: 10,
        }}>
          <Icon name="alert" size={18} />
          <span>{error}</span>
        </div>
      )}

      {sent ? (
        <div style={{
          background: 'var(--bg-card)', border: '1px solid var(--success-border)',
          borderRadius: 'var(--radius-lg)', padding: 32, textAlign: 'center',
          boxShadow: 'var(--shadow-md)',
        }}>
          <div style={{
            width: 56, height: 56, borderRadius: '50%', background: 'var(--success-subtle)',
            color: 'var(--success)', display: 'flex', alignItems: 'center', justifyContent: 'center',
            margin: '0 auto 16px',
          }}>
            <Icon name="check" size={28} />
          </div>
          <h2 style={{ margin: '0 0 8px', fontSize: 20, fontWeight: 700, color: 'var(--text-main)' }}>
            Email Sent Successfully!
          </h2>
          <p style={{ margin: '0 0 20px', color: 'var(--text-secondary)', fontSize: 14 }}>
            Delivered to <strong style={{ color: 'var(--text-main)' }}>{sent.to}</strong> on {new Date(sent.sent_at).toLocaleString()}.
            The thread is now actively monitored for recruiter responses.
          </p>
          <button className="btn-primary" onClick={onClose}>
            Back to Dashboard
          </button>
        </div>
      ) : draft && (
        <div style={{
          background: 'var(--bg-card)', border: '1px solid var(--border)',
          borderRadius: 'var(--radius-lg)', boxShadow: 'var(--shadow-md)', overflow: 'hidden',
        }}>
          {/* Card Header & Tabs */}
          <div style={{
            display: 'flex', alignItems: 'center', justifyContent: 'space-between',
            borderBottom: '1px solid var(--border)', background: '#fafbfc', padding: '10px 20px',
          }}>
            <div style={{ display: 'flex', gap: 6 }}>
              <button
                className={activeTab === 'edit' ? 'btn-primary btn-sm' : 'btn-ghost btn-sm'}
                onClick={() => setActiveTab('edit')}
              >
                Draft Editor
              </button>
              <button
                className={activeTab === 'preview' ? 'btn-primary btn-sm' : 'btn-ghost btn-sm'}
                onClick={() => setActiveTab('preview')}
              >
                Live Inbox Preview
              </button>
            </div>
            {dirty && (
              <span style={{ fontSize: 12, color: 'var(--warning)', fontWeight: 500 }}>
                ● Unsaved changes
              </span>
            )}
          </div>

          <div style={{ padding: 24 }}>
            {activeTab === 'edit' ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                <div>
                  <label style={{
                    fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)',
                    textTransform: 'uppercase', letterSpacing: '0.04em', display: 'block', marginBottom: 6,
                  }}>
                    Email Subject Line
                  </label>
                  <input
                    value={subject}
                    onChange={(e) => setSubject(e.target.value)}
                    style={{ fontSize: 14, fontWeight: 500 }}
                    placeholder="Subject line..."
                  />
                </div>

                <div>
                  <label style={{
                    fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)',
                    textTransform: 'uppercase', letterSpacing: '0.04em', display: 'block', marginBottom: 6,
                  }}>
                    Email Body (Markdown / Plain Text)
                  </label>
                  <textarea
                    rows={16}
                    value={body}
                    onChange={(e) => setBody(e.target.value)}
                    style={{
                      fontFamily: 'var(--font-mono)', fontSize: 13.5, lineHeight: 1.6,
                      background: '#fdfdfe',
                    }}
                    placeholder="Write your email pitch..."
                  />
                </div>

                {attachments.length > 0 && (
                  <div style={{
                    display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px',
                    background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)',
                    border: '1px solid var(--border)', fontSize: 13,
                  }}>
                    <Icon name="paperclip" size={15} color="var(--primary)" />
                    <span style={{ fontWeight: 500, color: 'var(--text-secondary)' }}>Attached:</span>
                    {attachments.map((p, idx) => (
                      <span key={idx} className="badge" style={{
                        background: '#ffffff', border: '1px solid var(--border)', color: 'var(--text-main)',
                      }}>
                        {p.split(/[\\/]/).pop()}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              /* Live Gmail Inbox Preview */
              <div style={{
                background: '#ffffff', border: '1px solid #d1d5db', borderRadius: 'var(--radius-md)',
                padding: 24, boxShadow: 'var(--shadow-sm)',
              }}>
                <div style={{
                  borderBottom: '1px solid var(--border)', paddingBottom: 16, marginBottom: 18,
                }}>
                  <h3 style={{ margin: '0 0 10px', fontSize: 18, fontWeight: 700, color: '#111827' }}>
                    {subject || '(No Subject)'}
                  </h3>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 13, color: 'var(--text-secondary)' }}>
                    <div style={{
                      width: 32, height: 32, borderRadius: '50%', background: 'var(--primary-subtle)',
                      color: 'var(--primary)', display: 'flex', alignItems: 'center', justifyContent: 'center',
                      fontWeight: 600, fontSize: 13,
                    }}>
                      You
                    </div>
                    <div>
                      <div><strong>You</strong> &lt;you@gmail.com&gt;</div>
                      <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>to recruiter (preview mode)</div>
                    </div>
                  </div>
                </div>

                <div style={{
                  whiteSpace: 'pre-wrap', lineHeight: 1.7, fontSize: 14, color: '#1f2937',
                  minHeight: 180,
                }}>
                  {body}
                </div>

                {attachments.length > 0 && (
                  <div style={{
                    marginTop: 24, paddingTop: 14, borderTop: '1px dashed var(--border)',
                    display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--text-muted)',
                  }}>
                    <Icon name="paperclip" size={14} />
                    <span>Attached: {attachments.map(p => p.split(/[\\/]/).pop()).join(', ')}</span>
                  </div>
                )}
              </div>
            )}

            {match && (
              <details style={{
                marginTop: 16, padding: '12px 14px', border: '1px solid var(--border)',
                borderRadius: 'var(--radius-md)', background: 'var(--bg-card-subtle)',
              }}>
                <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600 }}>
                  <ScoreBadge match={match} /> Resume match for this job
                </summary>
                <div style={{ marginTop: 12 }}><MatchDetails match={match} /></div>
              </details>
            )}

            {/* Bottom Actions Bar */}
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
              marginTop: 24, paddingTop: 18, borderTop: '1px solid var(--border)',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <button
                  className="btn-primary"
                  onClick={approve}
                  disabled={!!busy}
                  title="Shortcut: ⌘ + Enter"
                >
                  {busy === 'approve' ? (
                    <><Icon name="refresh" size={14} className="spinner" /> Sending Mail…</>
                  ) : (
                    <><Icon name="send" size={14} /> Approve & Send Now</>
                  )}
                </button>
                <button
                  onClick={save}
                  disabled={!!busy || !dirty}
                >
                  {busy === 'save' ? 'Saving…' : 'Save Changes'}
                </button>
                <span style={{ fontSize: 12, color: 'var(--text-muted)', marginLeft: 6 }}>
                  (⌘ + Enter to send)
                </span>
              </div>

              <button
                className="btn-danger"
                onClick={reject}
                disabled={!!busy}
              >
                <Icon name="xCircle" size={14} /> Discard Draft
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
