/**
 * Motor local (app de escritorio): busca y entrega el video desde este equipo, sin
 * pasar por la VM. Ver engine/kinora_engine.py.
 *
 * La app publica `window.kinoraDesktop.engine = { port, token }`. Para probar en el
 * navegador, el motor en modo --dev imprime un enlace `#motor=puerto.secreto`.
 */
const STORAGE_KEY = 'kinora:engine';
const TOKEN_PREFIX = 'engine:';
// La página espera 55 s en total: pasado esto queda tiempo para que busque la VM.
const ENGINE_TIMEOUT = 25_000;

const valid = config => Number.isInteger(config?.port) && config.port > 1023 && config.port < 65536
  && /^[0-9a-f]{32,128}$/.test(config.token || '');

function pairFromHash() {
  const match = /^#motor=(\d{4,5})\.([0-9a-f]{32,128})$/.exec(window.location.hash);
  if (!match) return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ port: Number(match[1]), token: match[2] }));
  } catch { /* sin almacenamiento no hay motor de prueba */ }
  window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search);
}

const isLocalWeb = () => /^(localhost|127\.0\.0\.1)$/.test(window.location.hostname);

// Al cargar el módulo: el enrutador limpia el hash en cuanto arranca la página.
if (typeof window !== 'undefined' && isLocalWeb()) pairFromHash();

export function engineConfig() {
  if (typeof window === 'undefined') return null;
  const own = window.kinoraDesktop?.engine;
  if (own) return valid(own) ? own : null;
  if (!isLocalWeb()) return null;
  try {
    const saved = JSON.parse(window.localStorage.getItem(STORAGE_KEY));
    return valid(saved) ? saved : null;
  } catch {
    return null;
  }
}

export const isEngineToken = value => String(value || '').startsWith(TOKEN_PREFIX);

/** Proveedores ya usados: hace de `alt_token`, sin firma porque no sale del equipo. */
export const engineToken = used => TOKEN_PREFIX + used.join(',');

export function engineRequest(params, meta) {
  const used = isEngineToken(params.alt) ? params.alt.slice(TOKEN_PREFIX.length).split(',').filter(Boolean) : [];
  const renew = isEngineToken(params.renew) ? params.renew.slice(TOKEN_PREFIX.length).split(',').filter(Boolean) : [];
  return {
    id: String(params.id), media: params.media === 'movie' ? 'movie' : 'tv', lang: params.lang,
    season: params.season, episode: params.episode, imdb: params.imdb || undefined,
    exclude: renew.length ? renew.slice(0, -1) : used,
    prefer: renew[renew.length - 1],
    fresh: params.nocache === '1' || renew.length > 0,
    meta,
  };
}

/**
 * ¿Le toca al motor? No, si lo que venía de él no se pudo reproducir (`playback_failed`)
 * o si el título ya pasó a la VM: su token no empieza por `engine:` y volver al motor
 * repetiría el mismo fallo.
 */
export const engineTurn = params => !params.playback_failed && !params.force_proxy
  && [params.alt, params.renew].every(token => !token || isEngineToken(token));

/** Busca con el motor. `null` = no hay motor o no encontró nada: sigue el servidor. */
export async function engineStream(params, signal, config = engineConfig()) {
  if (!config || !engineTurn(params)) return null;
  const limit = AbortSignal.timeout(ENGINE_TIMEOUT);
  try {
    const query = new URLSearchParams({ id: params.id, media: params.media === 'movie' ? 'movie' : 'tv' });
    // También comprueba el control parental: sin permiso no hay ficha ni búsqueda.
    const title = await fetch(`/api/engine/title?${query}`, {
      signal: signal ? AbortSignal.any([signal, limit]) : limit,
      credentials: 'same-origin', cache: 'no-store', referrerPolicy: 'same-origin',
    });
    if (!title.ok) return null;
    const response = await fetch(`http://127.0.0.1:${config.port}/resolve`, {
      method: 'POST', signal: signal ? AbortSignal.any([signal, limit]) : limit, credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer',
      headers: { 'Content-Type': 'application/json', 'X-Kinora-Engine': config.token },
      body: JSON.stringify(engineRequest(params, (await title.json()).title)),
    });
    const data = response.ok ? await response.json() : null;
    globalThis.kinoraTv?.search(true);
    if (!data?.ok || !data.streams?.length) return null;
    return { ...data, alt_token: engineToken(data.used || []) };
  } catch (error) {
    if (signal?.aborted) throw error;
    // La app de TV cuenta las veces seguidas que no llega: a la tercera, este televisor usa la VM.
    if (limit.aborted) globalThis.kinoraTv?.search(false);
    return null;
  }
}
