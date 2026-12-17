// Fired when the API rejects our session, so AuthGate can show the login form.
export const AUTH_EVENT = 'applier:unauthorized'
// localStorage key: the finished bulk-send run whose banner was already shown.
export const BULK_SEEN_KEY = 'applier:bulkBannerSeen'

async function req(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    cache: 'no-store', // always show live pipeline data
    ...options,
  })
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    window.dispatchEvent(new Event(AUTH_EVENT))
  }
  const text = await res.text()
  let data = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (!res.ok) {
    throw new Error(data?.detail || text || `${res.status} ${res.statusText}`)
  }
  return data
}

export const api = {
  me: () => req('/api/auth/me'),
  login: (password) =>
    req('/api/auth/login', { method: 'POST', body: JSON.stringify({ password }) }),
  logout: () => req('/api/auth/logout', { method: 'POST' }),
  dashboard: () => req('/api/dashboard'),
  getDraft: (id) => req(`/api/drafts/${id}`),
  editDraft: (id, body) => req(`/api/drafts/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  approveDraft: (id) => req(`/api/drafts/${id}/approve`, { method: 'POST' }),
  rejectDraft: (id) => req(`/api/drafts/${id}/reject`, { method: 'POST' }),
  batchApprove: (batchId) => req(`/api/drafts/batch/${batchId}/approve`, { method: 'POST' }),
  generateDrafts: (companyIds) =>
    req('/api/drafts/batch/generate', {
      method: 'POST',
      body: JSON.stringify({ company_ids: companyIds }),
    }),
  discover: (companyId) => req(`/api/companies/${companyId}/discover`, { method: 'POST', body: '{}' }),
  manualContact: (body) =>
    req('/api/companies/manual-contact', { method: 'POST', body: JSON.stringify(body) }),
  quickSend: (body) =>
    req('/api/companies/quick-send', { method: 'POST', body: JSON.stringify(body) }),
  draftMatch: (id) => req(`/api/drafts/${id}/match`),
  jobMatches: () => req('/api/jobs/matches'),
  jobsStatus: () => req('/api/jobs/status'),
  queue: () => req('/api/queue'),
  pollReplies: () => req('/api/jobs/poll-replies', { method: 'POST' }),
  checkGhosting: () => req('/api/jobs/check-ghosting', { method: 'POST' }),
  sendAll: (at) =>
    req(`/api/drafts/send-all${at ? `?at=${encodeURIComponent(at)}` : ''}`, { method: 'POST' }),
  sendAllStatus: () => req('/api/drafts/send-all'),
  sendAllStop: () => req('/api/drafts/send-all/stop', { method: 'POST' }),
}
