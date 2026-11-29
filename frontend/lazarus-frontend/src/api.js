import { normalizeSmsDraft, smsBudget } from './sms.js'

// Thin client for the Lazarus API (backend/). Every path is under /api.

async function request(method, path, body) {
  const res = await fetch(`/api${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = data?.detail
    throw new Error(
      typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `HTTP ${res.status}`,
    )
  }
  return data
}

const get = (path) => request('GET', path)
const post = (path, body) => request('POST', path, body)

export const api = {
  health: () => get('/health'),
  config: () => get('/config'),
  reset: () => post('/reset'),

  customers: (query) => get(`/customer-directory?q=${encodeURIComponent(query)}`),
  leads: () => get('/leads'),
  lead: (id) => get(`/leads/${id}`),
  previewServiceDraft: (id) => get(`/service-requests/${encodeURIComponent(id)}/customer-draft`),
  saveServiceDraft: (id, text) => post(`/service-requests/${encodeURIComponent(id)}/customer-draft`, { text }),
  services: () => get('/service-requests'),
  inventory: () => get('/inventory'),
  previewBriefingSms: () => get('/briefing-sms'),
  sendBriefingSms: (token) => post('/briefing-sms', { token }),
  morningReport: (employeeId) => get(`/employees/${encodeURIComponent(employeeId)}/morning-report`),
  previewAudience: (audience, topic) => post('/message-audience/preview', { audience, topic }),
  saveAudienceDraft: (recipients, text, callContacts) => post('/message-audience/draft', { recipients, text, call_contacts: callContacts }),
  askParts: (question, context) => post('/parts/ask', { question, context }),

  // `wait=true`: resolve after the workflow (and follow-up events) finish.
  scanLeads: () => post('/leads/scan?wait=true'),
  revive: (leadId) => post(`/leads/${leadId}/revive?wait=true`),
  reply: (leadId, text) => post(`/leads/${leadId}/replies?wait=true`, { text }),
  partsDelayed: (serviceId) => post(`/service-requests/${serviceId}/delayed?wait=true`),

  actions: (status) => get(`/actions${status ? `?status=${status}` : ''}`),
  approve: (id, revision) => post(`/actions/${id}/approve`, revision ? { revision } : undefined),
  editDraft: (id, revision, text, regenerate) =>
    request('PATCH', `/actions/${id}/draft?regenerate=${regenerate}`, { revision, text }),
  sendDraft: (id, revision) => post(`/actions/${id}/send`, { revision }),
  reject: (id, reason) => post(`/actions/${id}/reject`, { reason }),

  // Secretary: scheduled briefing calls, callbacks, team status.
  employees: () => get('/employees'),
  briefing: (id) => get(`/employees/${encodeURIComponent(id)}/briefing`),
  setCallPreference: (id, changes) => request('PUT', `/employees/${encodeURIComponent(id)}/call-preference`, changes),
  callNow: (id) => post(`/employees/${encodeURIComponent(id)}/call-now?wait=true`),
  // Starts the call and returns at once with its call_id; poll callLogs() for the result.
  startCallNow: (id) => post(`/employees/${encodeURIComponent(id)}/call-now`),
  callbacks: () => get('/callbacks'),
  callLogs: () => get('/call-logs'),
  teamStatus: () => get('/team-status'),

  activity: (since) => get(`/activity?since=${since}`),

  startCall: (serviceId) => post('/calls', { service_id: serviceId }),
  sayToCall: (callId, text) => post(`/calls/${callId}/messages`, { text }),
  endCall: (callId) => post(`/calls/${callId}/end`),
}

export async function prepareAudienceDraft(audience, topic) {
  const scope = audience.replace(/^all the\s+/i, 'the ').replace(/\b(?:all\s+)?(?:the\s+)?active customers?\b/gi, 'active leads')
  const subject = topic.replace(/\bdiscounton\b/gi, 'discount on')
  const brief = /^(?:our|the|a)\s+(?:new\s+)?(?:promotion|offer|sale|discount)\b/i.test(subject)
    ? 'We wanted to let you know about ' + subject.replace(/[.!?]+$/, '') + '. Contact us for details.'
    : subject
  const result = await api.previewAudience(scope, brief)
  const terms = topic.match(/(?:[$%]\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*[$%]|\d+\s+(?:months?|years?))/gi) ?? []
  if (!result.recipients.length) return result
  const hasSms = result.recipients.some((recipient) => recipient.channel === 'sms')
  const preservesTerms = terms.every((term) => result.text.toLowerCase().includes(term.toLowerCase()))
  const text = preservesTerms ? result.text : 'Hello,\n\n' + brief + '\n\nThank you.'
  if (!hasSms) return { ...result, text }
  const normalized = normalizeSmsDraft(text)
  if (!smsBudget(normalized).over) return { ...result, text: normalized }
  const compact = normalizeSmsDraft(brief)
  return { ...result, text: compact }
}
