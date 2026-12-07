import { useCallback, useEffect, useState } from 'react'
import { api, AUTH_EVENT, BULK_SEEN_KEY } from './api'
import IdleTimer from './IdleTimer'

// Shows a password screen until the API accepts our session cookie.
export default function AuthGate({ children }) {
  const [status, setStatus] = useState('checking') // checking | in | out
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [idleTimeout, setIdleTimeout] = useState(600) // seconds; server sends the real value
  const [notice, setNotice] = useState('')

  const onIdleTimeout = useCallback(async () => {
    try {
      await api.logout()
    } catch {
      /* the server session expires on its own anyway */
    }
    setNotice(`You were signed out after ${Math.round(idleTimeout / 60)} minutes of inactivity.`)
    setStatus('out')
  }, [idleTimeout])

  useEffect(() => {
    api
      .me()
      .then((r) => {
        if (r.idle_timeout_seconds) setIdleTimeout(r.idle_timeout_seconds)
        setStatus(r.authenticated ? 'in' : 'out')
      })
      .catch(() => setStatus('out'))
    const onExpired = () => setStatus('out')
    window.addEventListener(AUTH_EVENT, onExpired)
    return () => window.removeEventListener(AUTH_EVENT, onExpired)
  }, [])

  if (status === 'in')
    return (
      <>
        {children}
        <IdleTimer timeoutSeconds={idleTimeout} onTimeout={onIdleTimeout} />
      </>
    )
  if (status === 'checking') return null

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const r = await api.login(password)
      if (r?.idle_timeout_seconds) setIdleTimeout(r.idle_timeout_seconds)
      setPassword('')
      setNotice('')
      try {
        window.localStorage.removeItem(BULK_SEEN_KEY) // show the last bulk-send result once after sign-in
      } catch {
        /* ignore */
      }
      setStatus('in')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'grid',
        placeItems: 'center',
        background: 'var(--bg-main)',
        padding: 16,
      }}
    >
      <form
        onSubmit={submit}
        style={{
          width: '100%',
          maxWidth: 360,
          background: 'var(--bg-card)',
          border: '1px solid var(--border)',
          borderRadius: 12,
          padding: 24,
          display: 'grid',
          gap: 12,
        }}
      >
        <img src="/logo.svg" alt="" width={44} height={44} style={{ display: 'block', borderRadius: 10 }} />
        <h1 style={{ margin: 0, fontSize: 20, color: 'var(--text-main)' }}>ColdEmailAgent</h1>
        {notice && (
          <div
            role="status"
            style={{
              background: 'var(--warning-subtle)',
              border: '1px solid var(--warning-border)',
              color: 'var(--warning)',
              borderRadius: 8,
              padding: '8px 10px',
              fontSize: 13,
            }}
          >
            {notice}
          </div>
        )}
        <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
          Enter the dashboard password to continue.
        </p>
        <input
          type="password"
          autoFocus
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="Password"
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: '1px solid var(--border)',
            fontSize: 14,
          }}
        />
        {error && <div style={{ color: 'var(--danger)', fontSize: 13 }}>{error}</div>}
        <button
          type="submit"
          disabled={busy || !password}
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: 'none',
            background: 'var(--primary)',
            color: 'var(--text-inverted)',
            fontWeight: 600,
            cursor: busy ? 'wait' : 'pointer',
          }}
        >
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
