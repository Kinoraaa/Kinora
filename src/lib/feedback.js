export const FEEDBACK_CATEGORIES = ['feedback', 'suggestion', 'bug', 'content'];
export const FEEDBACK_STATUSES = ['new', 'review', 'resolved', 'declined'];
export const FEEDBACK_CLOSED = ['resolved', 'declined'];
export const FEEDBACK_PATH = '/api/feedback';
export const MOD_FEEDBACK_PATH = '/api/mod/feedback';
/** Una conversación cambió (respuesta o estado): la bandeja de moderación se actualiza. */
export const FEEDBACK_CHANGED = 'kinora:feedback-changed';

/** Cada envío es un chat del panel de Amigos con esta clave. */
export const ticketChat = id => `fb:${id}`;
export const isTicketChat = chat => /^fb:\d+$/.test(String(chat || ''));
export const announceFeedbackChange = () => window.dispatchEvent(new Event(FEEDBACK_CHANGED));

export async function feedbackRequest(path, { signal, body } = {}) {
  const response = await fetch(path, {
    credentials: 'same-origin',
    cache: 'no-store',
    signal,
    ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {})
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data?.ok) {
    throw new Error(response.status === 429 ? 'rate_limit' : data?.error || 'unavailable');
  }
  return data;
}

export async function setFeedbackStatus(id, status) {
  const data = await feedbackRequest(MOD_FEEDBACK_PATH, { body: { id, status } });
  announceFeedbackChange();
  return data;
}
