// Lo que la app le da a la página de Kinora. Se carga antes que la web en cada visita.
(() => {
  // Los anuncios van en marcos: ahí no hay nada de esto.
  if (window !== window.top || location.origin !== '__HOME__' || !window.chrome?.webview) return;
  const host = window.chrome.webview;
  const request = window.fetch.bind(window);
  const waiting = new Map();
  const listeners = new Set();
  let last = 0;
  let pending = null;
  let cancelled = false;

  host.addEventListener('message', event => {
    if (event.data?.cancel) cancelled = true;
    waiting.get(event.data?.id)?.(event.data.ok === true);
    waiting.delete(event.data?.id);
  });
  const ask = data => new Promise(resolve => {
    const id = ++last;
    waiting.set(id, resolve);
    host.postMessage({ ...data, id });
  });
  const hex = bytes => [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('');
  const call = (path, body) => request(path, {
    credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin',
    signal: AbortSignal.timeout(10000),
    ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
  });

  // La cuenta se elige en el navegador de la persona; aquí solo se espera su permiso.
  async function link() {
    cancelled = false;
    const proof = hex(crypto.getRandomValues(new Uint8Array(32)));
    const proof_hash = hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(proof))));
    const started = await call('/api/auth/desktop/start', { proof_hash });
    if (!started.ok) return { error: 'session_failed' };
    const { id, code, expires_in } = await started.json();
    if (!Number.isFinite(expires_in)) return { error: 'session_failed' };
    const deadline = Date.now() + Math.min(300, expires_in) * 1000;
    if (!await ask({ type: 'sign-in', request: id, code })) return { error: 'cancelled' };
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 2500));
      if (cancelled) return { error: 'cancelled' };
      const redeem = await call('/api/auth/desktop/redeem', { id, proof }).catch(() => null);
      if (!redeem || [202, 429, 502, 503, 504].includes(redeem.status)) continue;
      if (!redeem.ok) return { error: redeem.status === 410 ? 'timeout' : 'session_failed' };
      const session = await call('/api/session').then(response => response.json());
      if (!session?.ok || !session.user?.id) return { error: 'session_failed' };
      listeners.forEach(listener => listener());
      host.postMessage({ type: 'focus' });
      return { user: session.user };
    }
    return { error: 'timeout' };
  }

  const api = {
    signIn: () => {
      pending ??= link().catch(() => ({ error: 'session_failed' })).finally(() => { pending = null; });
      return pending;
    },
    onChanged: callback => {
      listeners.add(callback);
      return () => listeners.delete(callback);
    },
  };
  const engine = __ENGINE__;
  if (engine) api.engine = Object.freeze(engine);
  Object.defineProperty(window, 'kinoraDesktop', { value: Object.freeze(api) });
})();
