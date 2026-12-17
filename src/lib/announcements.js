// Anuncios de la campana (changelog / general) y navegación interna sin recargar.
export const ADMIN_ANNOUNCEMENTS_PATH = '/api/admin/announcements';
export const ANNOUNCEMENT_KINDS = ['premiere', 'changelog', 'general'];

// Misma regla que el servidor: solo pósters del CDN de TMDB.
const POSTER_RE = /^https:\/\/image\.tmdb\.org\/t\/p\/(?:w\d{2,4}|original)\/[A-Za-z0-9_-]{1,80}\.(?:jpg|jpeg|png|webp)$/;

/** Póster de TMDB válido o '' (nunca una URL arbitraria en la campana). */
export function posterImage(value) {
  const raw = String(value ?? '').trim();
  return POSTER_RE.test(raw) ? raw : '';
}
export const ANNOUNCEMENT_LIMITS = { title: 90, message: 2000, link: 300 };
export const NAVIGATE_EVENT = 'kinora:navigate';
export const FEEDBACK_OPEN = 'kinora:feedback-open';

const SITE_HOSTS = new Set(['kinora.com.co', 'www.kinora.com.co']);

/**
 * Ruta interna ('/series/dune?x=1') o '' si el enlace no es de Kinora.
 * Misma regla que el servidor: nada de otros dominios, `javascript:`, `//host` ni /api.
 */
export function internalPath(value) {
  const raw = String(value ?? '').trim();
  if (!raw || raw.length > ANNOUNCEMENT_LIMITS.link || /[\\\s\u0000-\u001f\u007f]/.test(raw)) return '';
  let url;
  try {
    url = new URL(raw, window.location.origin);
  } catch {
    return '';
  }
  const absolute = /^[a-z][a-z0-9+.-]*:/i.test(raw) || raw.startsWith('//');
  if (absolute) {
    if (url.protocol !== 'https:' || !SITE_HOSTS.has(url.hostname) || url.port || url.username || url.password) return '';
  } else if (!raw.startsWith('/')) {
    return '';
  }
  if (url.pathname.startsWith('//') || /^\/api(\/|$)/i.test(url.pathname)) return '';
  return `${url.pathname}${url.search}`;
}

export function navigateInternal(link) {
  const path = internalPath(link);
  if (path) window.dispatchEvent(new CustomEvent(NAVIGATE_EVENT, { detail: { path } }));
  return Boolean(path);
}

export function openFeedback() {
  window.dispatchEvent(new Event(FEEDBACK_OPEN));
}

export async function requestAnnouncements(options = {}) {
  const { body, ...rest } = options;
  const response = await fetch(ADMIN_ANNOUNCEMENTS_PATH, {
    credentials: 'same-origin',
    cache: 'no-store',
    ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    ...rest
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data?.ok) throw new Error(data?.error || 'unavailable');
  return data;
}
