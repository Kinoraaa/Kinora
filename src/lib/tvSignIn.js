import { inTvApp } from './tvDevice.js';

/**
 * Inicio de sesión con el celular cuando la app de TV no logra unirse a la página.
 *
 * En navegadores del sistema sin actualizar (WebView anterior a ~110) la app no puede publicar
 * `window.kinoraDesktop`, y Google o Discord intentaban abrir una ventana que el televisor bloquea.
 * Es el mismo canje de `desktop/app/bridge.js`: la cuenta se elige en el celular y el QR lo
 * enseña `TvRemoteHost`.
 */
const POLL_MS = 2500;
const REQUEST_MS = 10_000;
const RETRY = [202, 429, 502, 503, 504];

const hex = bytes => Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
const pause = ms => new Promise(resolve => { setTimeout(resolve, ms); });

async function call(path, body) {
  const limit = new AbortController();
  const timer = setTimeout(() => limit.abort(), REQUEST_MS);
  try {
    const response = await fetch(path, {
      credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: limit.signal,
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {})
    });
    return { status: response.status, ok: response.ok, data: await response.json().catch(() => null) };
  } finally {
    clearTimeout(timer);
  }
}

export async function linkWithPhone(wait = pause) {
  const proof = hex(crypto.getRandomValues(new Uint8Array(32)));
  const proof_hash = hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(proof))));
  const started = await call('/api/auth/desktop/start', { proof_hash });
  const { id, code, expires_in } = started.data || {};
  if (!started.ok || !Number.isFinite(expires_in)) return { error: 'session_failed' };

  let shown = false;
  let cancelled = false;
  window.dispatchEvent(new CustomEvent('kinora:tv-signin', {
    detail: { request: id, code, reply: ok => { shown = ok; }, cancel: () => { cancelled = true; } }
  }));
  if (!shown) return { error: 'session_failed' };
  try {
    const deadline = Date.now() + Math.min(300, expires_in) * 1000;
    while (Date.now() < deadline) {
      await wait(POLL_MS);
      if (cancelled) return { error: 'cancelled' };
      const redeem = await call('/api/auth/desktop/redeem', { id, proof }).catch(() => null);
      if (!redeem || RETRY.includes(redeem.status)) continue;
      if (!redeem.ok) return { error: redeem.status === 410 ? 'timeout' : 'session_failed' };
      const session = await call('/api/session');
      return session.data?.ok && session.data.user?.id ? { user: session.data.user } : { error: 'session_failed' };
    }
    return { error: 'timeout' };
  } finally {
    window.dispatchEvent(new CustomEvent('kinora:tv-signin-done'));
  }
}

export function installTvSignIn() {
  if (!inTvApp() || window.kinoraDesktop) return;
  let pending = null;
  window.kinoraDesktop = {
    signIn() {
      if (!pending) {
        pending = linkWithPhone().catch(() => ({ error: 'session_failed' })).finally(() => { pending = null; });
      }
      return pending;
    }
  };
}
