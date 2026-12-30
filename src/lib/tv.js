import { api } from './media';
import { slugify } from './routes';

const MONO = [
  ['#4f8dff', '#2251c9'],
  ['#7c5cff', '#3b2b8f'],
  ['#22b8cf', '#0b6b7d'],
  ['#ff7a59', '#a8321c'],
  ['#e83e8c', '#8a1450'],
  ['#f5b400', '#8a6200'],
  ['#3ecf8e', '#12734a']
];

const hash = value => {
  let total = 0;
  for (let i = 0; i < value.length; i += 1) total = (total * 31 + value.charCodeAt(i)) % 100000;
  return total;
};

/** Iniciales del canal para el logo de respaldo (máx. 2 caracteres). */
export const initials = name =>
  String(name || '')
    .replace(/[^\p{L}\p{N} ]+/gu, ' ')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(word => word[0])
    .join('')
    .toUpperCase() || 'TV';

/** Par de colores estable para el logo de respaldo. */
export const markColors = name => {
  const [a, b] = MONO[hash(String(name || '')) % MONO.length];
  return { a, b };
};

// La lista de canales se guarda en el navegador: quien vuelve la ve al instante
// mientras se comprueba si cambió (partidos, canales caídos).
const CATALOG_STORE = 'kinora-tv-1';
const CATALOG_FRESH = 60_000;
const CATALOG_KEEP = 12 * 3600_000;
const catalogs = new Map();

/** Listas ya cargadas en esta visita, por idioma. */
export const knownTvCatalogs = () =>
  Object.fromEntries([...catalogs].map(([language, entry]) => [language, entry.categories]));

async function storedCatalog(url) {
  try {
    const kept = await (await caches.open(CATALOG_STORE)).match(url);
    if (!kept || Date.now() - Number(kept.headers.get('x-kept-at')) > CATALOG_KEEP) return null;
    return { etag: kept.headers.get('etag') || '', categories: (await kept.json()).categories ?? [] };
  } catch {
    return null; // navegadores de TV viejos o almacenamiento bloqueado
  }
}

async function storeCatalog(url, etag, text) {
  try {
    await (await caches.open(CATALOG_STORE)).put(url, new Response(text, {
      headers: { 'content-type': 'application/json', etag, 'x-kept-at': String(Date.now()) }
    }));
  } catch {
    /* sin espacio o sin permiso: se vuelve a pedir la próxima vez */
  }
}

/** Canales de un idioma. `onStored` recibe antes la copia guardada, si la hay. */
export async function loadTvCatalog(language, signal, onStored) {
  const known = catalogs.get(language);
  if (known && Date.now() - known.at < CATALOG_FRESH) return known.categories;
  const url = `/api/tv/catalog?${new URLSearchParams({ language })}`;
  let answered = false;
  const stored = known ? Promise.resolve(known) : storedCatalog(url).then(entry => {
    if (entry?.categories.length && !answered && !signal?.aborted) onStored?.(entry.categories);
    return entry;
  });
  const response = await fetch(url, { credentials: 'same-origin', signal });
  if (!response.ok) throw new Error('tv_catalog_unavailable');
  const text = await response.text();
  answered = true;
  const etag = (response.headers.get('etag') || '').replace(/^W\//, '');
  const previous = await stored;
  // Sin cambios se devuelve la misma lista, para no redibujar los canales.
  const categories = etag && previous?.etag === etag ? previous.categories : JSON.parse(text).categories ?? [];
  if (categories.length) {
    catalogs.set(language, { at: Date.now(), etag, categories });
    void storeCatalog(url, etag, text);
  }
  return categories;
}

export const channelCatalog = slug => {
  if (slug.startsWith('en-')) return 'en';
  if (slug.startsWith('intl-')) return 'intl';
  return null;
};

export const channelSlug = channel => (channel ? channel.slug || slugify(channel.name) : '');

export function findChannelBySlug(value, channels = []) {
  const wanted = slugify(String(value ?? ''));
  if (!wanted || !Array.isArray(channels)) return null;
  return (
    channels.find(channel => channelSlug(channel) === wanted) ??
    channels.find(channel => slugify(channel.id) === wanted) ??
    null
  );
}

/** Ruta compartible del canal. */
export const channelPath = channel => (channel ? `/tv/${channelSlug(channel)}` : '/tv');

export const loadChannelStreams = (channel, signal) =>
  api('/api/tv/play', { channel }, signal);

/** Cuenta al servidor si el canal cargó: los que fallan a varios usuarios se ocultan. */
export function reportChannel(channel, played) {
  // Sin internet el fallo es del usuario, no del canal.
  if (!played && navigator.onLine === false) return;
  fetch('/api/tv/report', {
    method: 'POST',
    headers: { 'X-Kinora-Channel': encodeURIComponent(channel), 'X-Kinora-Played': played ? '1' : '0' },
    credentials: 'same-origin',
    referrerPolicy: 'same-origin',
    keepalive: true
  }).catch(() => {});
}

export function tvPlusWatchUrl(value) {
  try {
    const link = new URL(value);
    return link.origin === 'https://www.tvplusgratis.org' && !link.username && !link.password
      && !link.search && !link.hash && /^\/[a-z0-9]+(?:-[a-z0-9]+)*-en-vivo\.php$/.test(link.pathname)
      ? link.href
      : '';
  } catch {
    return '';
  }
}

/** Imagen Open Graph del canal (el backend compone logo + marca). */
export const channelOgImage = channel =>
  channel ? `https://kinora.com.co/og/channel/${encodeURIComponent(channel.id)}.png` : '';
