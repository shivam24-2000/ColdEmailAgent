import { useEffect, useState } from 'react'
import { api, AUTH_EVENT } from './api'

// Shows a password screen until the API accepts our session cookie.
export default function AuthGate({ children }) {
  const [status, setStatus] = useState('checking') // checking | in | out
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api
      .me()
      .then((r) => setStatus(r.authenticated ? 'in' : 'out'))
      .catch(() => setStatus('out'))
    const onExpired = () => setStatus('out')
    window.addEventListener(AUTH_EVENT, onExpired)
    return () => window.removeEventListener(AUTH_EVENT, onExpired)
  }, [])

  if (status === 'in') return children
  if (status === 'checking') return null

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api.login(password)
      setPassword('')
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
        <h1 style={{ margin: 0, fontSize: 20, color: 'var(--text-main)' }}>ColdEmailAgent</h1>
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
