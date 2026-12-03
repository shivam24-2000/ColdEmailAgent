import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'

// Signs out after `timeoutSeconds` without user activity, warning a minute
// before. The last-activity time lives in localStorage so every open tab
// shares one timer: activity in any tab keeps them all signed in.
const STORAGE_KEY = 'applier:lastActivity'
const WARN_SECONDS = 60
const KEEPALIVE_MS = 60_000 // refresh the server session at most once a minute
const ACTIVITY_EVENTS = ['mousemove', 'mousedown', 'keydown', 'scroll', 'touchstart', 'wheel']

function readLast() {
  try {
    const v = Number(window.localStorage.getItem(STORAGE_KEY))
    return Number.isFinite(v) && v > 0 ? v : null
  } catch {
    return null
  }
}

function writeLast(t) {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(t))
  } catch {
    /* private mode etc.: falls back to this tab's own timer */
  }
}

export default function IdleTimer({ timeoutSeconds = 600, onTimeout }) {
  const localLast = useRef(Date.now())
  const lastPing = useRef(Date.now())
  const warningRef = useRef(false)
  const [secondsLeft, setSecondsLeft] = useState(null) // null = no warning shown

  const lastActivity = () => Math.max(readLast() ?? 0, localLast.current)

  const markActive = useCallback(() => {
    const now = Date.now()
    localLast.current = now
    writeLast(now)
    // Keep the server-side session (sliding 10-minute cookie) alive while the
    // user is genuinely active, even if they aren't triggering API calls.
    if (now - lastPing.current > KEEPALIVE_MS) {
      lastPing.current = now
      api.me().catch(() => {})
    }
  }, [])

  // Record activity, except while the warning is up: then only the button counts.
  useEffect(() => {
    markActive()
    let throttled = false
    const onActivity = () => {
      if (warningRef.current || throttled) return
      throttled = true
      setTimeout(() => (throttled = false), 1000)
      markActive()
    }
    ACTIVITY_EVENTS.forEach((e) => window.addEventListener(e, onActivity, { passive: true }))
    return () => ACTIVITY_EVENTS.forEach((e) => window.removeEventListener(e, onActivity))
  }, [markActive])

  // Check once a second.
  useEffect(() => {
    const tick = setInterval(() => {
      const idle = (Date.now() - lastActivity()) / 1000
      const left = Math.ceil(timeoutSeconds - idle)
      if (left <= 0) {
        clearInterval(tick)
        onTimeout()
      } else if (left <= WARN_SECONDS) {
        warningRef.current = true
        setSecondsLeft(left)
      } else if (warningRef.current) {
        // Another tab saw activity: dismiss our warning too.
        warningRef.current = false
        setSecondsLeft(null)
      }
    }, 1000)
    return () => clearInterval(tick)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeoutSeconds, onTimeout])

  const staySignedIn = () => {
    warningRef.current = false
    setSecondsLeft(null)
    lastPing.current = 0 // force an immediate server keep-alive
    markActive()
  }

  if (secondsLeft == null) return null

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="idle-title"
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(15, 23, 42, 0.45)',
        display: 'grid',
        placeItems: 'center',
        zIndex: 1000,
        padding: 16,
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: 380,
          background: 'var(--bg-card)',
          border: '1px solid var(--border)',
          borderRadius: 12,
          padding: 24,
          boxShadow: '0 20px 40px rgba(15, 23, 42, 0.2)',
          display: 'grid',
          gap: 12,
        }}
      >
        <h2 id="idle-title" style={{ margin: 0, fontSize: 18, color: 'var(--text-main)' }}>
          Still there?
        </h2>
        <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
          You've been inactive for a while. For security you'll be signed out in{' '}
          <strong style={{ color: 'var(--danger)' }}>
            {secondsLeft} second{secondsLeft === 1 ? '' : 's'}
          </strong>
          . Scheduled sends and background jobs keep running either way.
        </p>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 4 }}>
          <button className="btn-ghost" onClick={onTimeout}>
            Sign out now
          </button>
          <button className="btn-primary" onClick={staySignedIn} autoFocus>
            Stay signed in
          </button>
        </div>
      </div>
    </div>
  )
}
