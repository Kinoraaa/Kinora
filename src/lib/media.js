import { cachedCatalog, isCatalogPath } from './catalogCache.js';
import { renewVisit } from './visitGuard.js';
import { engineConfig, engineStream, isEngineToken } from './engine.js';

export const KIND_LABEL = { movie: 'Película', tv: 'Serie', anime: 'Anime' };
export const AUDIO_LABEL = { sub: 'Subtitulado', dub: 'Doblaje' };
export const AUDIO_SHORT = { sub: 'Sub', dub: 'Dob' };

const ACCOUNTS = ['#5ea0ff', '#7cc4ff', '#a98bff', '#ff7eb6', '#ffd23f', '#3fb8ff'];

export const mediaKey = item => `${item?.media ?? 'movie'}-${item?.id ?? item?.title ?? ''}`;

export const kindLabel = item => KIND_LABEL[item?.kind] ?? 'Película';

export const audioBadge = audios =>
  audios?.length ? audios.map(audio => AUDIO_SHORT[audio] ?? audio).join(' · ') : '';

// Filtro de audio original del título; decide qué cadena se reproduce, no el idioma de la ficha.
export const audioFilter = item =>
  item?.audio_filter ?? (item?.audio?.length ? item.audio.join(',') : 'sub');

export const formatVotes = votes => (votes ? Number(votes).toLocaleString('es-ES') : '');

// Adapta un título normalizado de TMDB al formato que espera ChromaGrid.
export const toChromaItem = (item, index, kindText) => ({
  ...item,
  image: item.poster ?? item.backdrop,
  subtitle: [kindText ?? kindLabel(item), item.year, item.rating ? `⭐ ${item.rating}` : null]
    .filter(Boolean)
    .join(' · '),
  accent: ACCOUNTS[index % ACCOUNTS.length],
  badge: audioBadge(item.audio)
});

// Rutas cuyos textos (títulos, sinopsis, nombres de temporadas/episodios) vienen
// de TMDB: deben pedirse en el idioma de la interfaz, nunca en el del audio.
const METADATA_PATHS = new Set([
  '/api/home',
  '/api/home/recommendations',
  '/api/detail',
  '/api/related',
  '/api/title_shelves',
  '/api/season',
  '/api/search',
  '/api/smart-search',
  '/api/browse',
  '/api/episode_video',
  '/api/genres'
]);

const UI_LOCALE_KEY = 'kinora_ui_locale';
const DUB_LANG_KEY = 'kinora_dub_lang';

const readStore = key => {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
};

/** Locale de la interfaz (lo guarda I18nProvider): es, en, pt, ja… */
export function apiLocale() {
  const saved = readStore(UI_LOCALE_KEY);
  if (saved) return saved;
  try {
    return String(navigator.language || 'en').slice(0, 5);
  } catch {
    return 'en';
  }
}

/**
 * Idioma con el que se piden los metadatos a la API.
 * Es el de la interfaz; en español se respeta castellano si es la preferencia
 * de reproducción, porque el locale de la UI no distingue es-ES de es-MX.
 */
export function metadataLocale() {
  const locale = String(apiLocale() || 'en');
  const base = locale.toLowerCase().replace('_', '-').split('-')[0];
  if (base === 'es') {
    const dub = String(readStore(DUB_LANG_KEY) || '').toLowerCase();
    return dub === 'es-es' || dub === 'castellano' ? 'es-ES' : 'es-MX';
  }
  return locale;
}

const protectedPlaybackPaths = new Set(['/api/stream', '/api/tv/play']);
// El iframe /embed/ corre en un marco de terceros: el servidor necesita saberlo
// para emitir cookies Partitioned (SameSite=None) en vez de SameSite=Strict/Lax.
const embedRequestHeaders = /^\/embed(?:\/|$)/.test(window.location.pathname)
  ? { 'X-Kinora-Embed': '1' } : {};
export const isPlaybackVerificationError = error => error?.message?.startsWith('media_turnstile_');
let mediaBootstrap = Promise.resolve();
let mediaSessionReady = false;

function playbackBootstrap(signal, { prefetch = false, onVerification, quiet = false, discreet = false } = {}) {
  // Serializar el bootstrap evita reemplazar la cookie en dos arranques paralelos.
  const pending = mediaBootstrap.then(async () => {
    if (prefetch && mediaSessionReady) return undefined;
    const response = await fetch('/api/session/bootstrap', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      headers: embedRequestHeaders,
      referrerPolicy: 'same-origin',
      priority: prefetch || quiet ? 'low' : 'auto',
    });
    const { challenge, error, turnstile } = await response.json();
    if (!response.ok || !challenge) {
      // Las precargas no recargan: cortarían el video que ya se está viendo.
      if (error === 'media_visit' && !prefetch && !quiet) renewVisit();
      throw Object.assign(new Error(error || 'media_session'), { status: response.status });
    }
    mediaSessionReady = true;
    if (prefetch || (quiet && !turnstile)) return undefined;
    let token;
    if (turnstile) {
      onVerification?.();
      const { verifyPlayback } = await import('./playbackTurnstile');
      token = await verifyPlayback(turnstile, challenge, apiLocale(), signal, { quiet: quiet || discreet || turnstile.guest === false });
    }
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(challenge));
    const proof = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
    return {
      'X-Kinora-Media': `${challenge}.${proof}`,
      ...(token ? { 'X-Kinora-Turnstile': token } : {}),
    };
  });
  mediaBootstrap = pending.catch(() => {});
  return pending;
}

/** `quiet: false` comprueba la sesión aunque no haga falta captcha (la app de celular, para los subtítulos). */
export async function primePlaybackVerification(signal, { quiet = true } = {}) {
  const headers = await playbackBootstrap(signal, { quiet });
  if (!headers) return;
  await fetch('/api/session/verify', {
    method: 'POST', headers: { ...headers, ...embedRequestHeaders }, signal, credentials: 'same-origin', cache: 'no-store',
    referrerPolicy: 'same-origin', priority: 'low',
  });
}

/** El reproductor ya buscó el video al entrar: esto anota que la persona sí lo puso a andar. */
export function reportPlaybackStarted() {
  mediaBootstrap.then(() => fetch('/api/stream/started', {
    method: 'POST', credentials: 'same-origin', cache: 'no-store',
    headers: embedRequestHeaders,
    referrerPolicy: 'same-origin', priority: 'low', keepalive: true,
  })).catch(() => {});
}

export function reportDirectRoute(ticket, played) {
  if (!ticket) return;
  fetch('/api/stream/feedback', {
    method: 'POST', credentials: 'same-origin', cache: 'no-store',
    referrerPolicy: 'same-origin', priority: 'low', keepalive: true,
    headers: { 'X-Kinora-Route': ticket, 'X-Kinora-Played': played ? '1' : '0' },
  }).catch(() => {});
}

async function readPlaybackRace(response, onCandidate) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let primary;
  let buffer = '';
  let finished = false;
  let unavailable;
  function receive(line) {
    if (!line) return;
    const { event, data } = JSON.parse(line);
    if (event === 'waiting') {
      onCandidate('waiting');
    } else if (event === 'primary' || event === 'backup') {
      if (!data?.ok || !data.streams?.length) throw new Error('stream_lookup_interrupted');
      if (event === 'primary') primary = data;
      onCandidate(event, data);
    } else if (event === 'done' || event === 'error') {
      finished = true;
      unavailable = data;
    }
  }
  try {
    while (!finished) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      lines.forEach(receive);
      if (done) {
        receive(buffer);
        break;
      }
    }
    if (!primary && (!finished || !unavailable?.error || unavailable.ok)) {
      throw new Error('stream_lookup_interrupted');
    }
    return primary || unavailable;
  } finally {
    if (!finished) reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function readAnswer(res) {
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const error = new Error(data?.error || `El servidor respondió ${res.status}`);
    error.status = res.status;
    error.retryAfter = Number(res.headers.get('Retry-After')) || 0;
    throw error;
  }
  return data;
}

export async function api(path, params = {}, signal, { onRequest, onVerification, onCandidate, discreet } = {}) {
  if (path === '/api/stream') {
    onRequest?.();
    const local = await engineStream(params, signal);
    if (local) return local;
    // Un token del motor no significa nada para el servidor.
    if (isEngineToken(params.renew)) return { ok: false, error: 'sources_unplayable', streams: [] };
    if (isEngineToken(params.alt)) params = { ...params, alt: undefined };
    params = { ...params, playback_failed: undefined };
  }
  const payload = METADATA_PATHS.has(path) ? { ...params, ui_lang: metadataLocale() } : params;
  const query = new URLSearchParams();
  Object.entries(payload).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') query.set(key, value);
  });
  const url = query.toString() ? `${path}?${query}` : path;
  if (isCatalogPath(path)) {
    return cachedCatalog(path, url, signal, async asked => {
      const res = await fetch(url, {
        signal: asked, referrerPolicy: 'same-origin', cache: 'no-store', credentials: 'same-origin'
      });
      return { data: await readAnswer(res), safe: res.headers.get('X-Kinora-Safe') === '1' };
    });
  }
  // Lo demás cambia en cada petición: nada se reutiliza desde la caché del navegador.
  const headers = protectedPlaybackPaths.has(path) ? await playbackBootstrap(signal, { onVerification, discreet }) : undefined;
  if (signal?.aborted) throw signal.reason;
  onRequest?.();
  const progressive = onCandidate && typeof ReadableStream !== 'undefined' && typeof TextDecoder !== 'undefined';
  const res = await fetch(url, {
    signal,
    headers: { ...headers, ...embedRequestHeaders, ...(progressive ? { Accept: 'application/x-ndjson' } : {}) },
    referrerPolicy: 'same-origin',
    cache: 'no-store',
    credentials: 'same-origin',
    priority: path === '/api/prefetch' || path === '/api/home/recommendations' ? 'low' : 'auto',
  });
  if (progressive && res.ok && res.body?.getReader
      && res.headers.get('Content-Type')?.includes('application/x-ndjson')) {
    onCandidate('started');
    return readPlaybackRace(res, onCandidate);
  }
  const data = await readAnswer(res);
  if (path === '/api/stream' && !data) throw new Error('stream_lookup_interrupted');
  return data;
}

/** Nombres de género en el idioma de la interfaz. */
export const loadGenres = (media, locale, signal) =>
  api('/api/genres', { media, lang: locale || 'es-MX' }, signal).then(data => data?.genres ?? []);

export async function prefetchMovie(params, signal) {
  // Con motor local la búsqueda queda guardada en este equipo y no ocupa la VM.
  if (engineConfig()) {
    await engineStream(params, signal);
    return;
  }
  await playbackBootstrap(signal, { prefetch: true });
  try {
    await api('/api/prefetch', params, signal);
  } catch (error) {
    if (error.message !== 'media_session' || signal?.aborted) return;
    mediaSessionReady = false;
    await playbackBootstrap(signal, { prefetch: true });
    await api('/api/prefetch', params, signal);
  }
}
