export const FEEDBACK_CATEGORIES = ['feedback', 'suggestion', 'bug', 'content'];
export const FEEDBACK_PATH = '/api/feedback';
export const MOD_FEEDBACK_PATH = '/api/mod/feedback';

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
