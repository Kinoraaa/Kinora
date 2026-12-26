// Rutas legibles para las pantallas de Kinora: /peliculas, /series, /series/dune…
// El nombre de la categoria se toma del idioma activo, con alias de todos los
// diccionarios para que un enlace viejo (o en otro idioma) siga resolviendo.
import { isDownloadsPath } from './appDownloads.js';
import { ROUTE_WORDS } from '../i18n/routeWords.js';

const FALLBACK = { movie: 'movies', tv: 'series', list: 'my-list', history: 'historial' };

/** Texto → segmento de URL. Conserva alfabetos no latinos (ru, ja, ar…). */
export function slugify(value) {
  return String(value ?? '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/['"’]/g, '')
    .replace(/[^\p{L}\p{N}\p{M}]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 90);
}

export const mediaOf = item => (item?.media === 'tv' ? 'tv' : 'movie');

export function categorySlug(media, t) {
  const kind = media === 'tv' ? 'tv' : 'movie';
  const word = kind === 'tv' ? t('home.series') : t('home.movies');
  return slugify(word) || FALLBACK[kind];
}

const CATEGORIES = new Map();
const LISTS = new Set();

const addCategory = (word, media) => {
  const slug = slugify(word);
  if (slug && !CATEGORIES.has(slug)) CATEGORIES.set(slug, media);
};

Object.keys(FALLBACK)
  .filter(key => key !== 'list')
  .forEach(key => CATEGORIES.set(FALLBACK[key], key));

Object.values(ROUTE_WORDS).forEach(([movies, series, list]) => {
  addCategory(movies, 'movie');
  addCategory(series, 'tv');
  LISTS.add(slugify(list));
});

// Alias cortos que la gente escribe a mano.
[
  ['movie', 'movie'],
  ['movies', 'movie'],
  ['film', 'movie'],
  ['films', 'movie'],
  ['pelicula', 'movie'],
  ['peliculas', 'movie'],

  ['serie', 'tv'],
  ['series', 'tv'],
  ['shows', 'tv']
].forEach(([word, media]) => addCategory(word, media));

['list', 'lista', 'mi-lista', 'my-list', 'minha-lista', 'meine-liste'].forEach(word => LISTS.add(slugify(word)));

// La categoría TV (canales en vivo) tiene su propia pantalla: /tv y /tv/canal.
// Se resuelve antes que las colecciones para que "tv" no caiga en Series.
const TV_PATHS = new Set(['tv', 'television', 'envivo', 'en-vivo', 'canales', 'live-tv']);

const HISTORIES = new Set(['historial', 'history', 'historico', 'historique']);
Object.values(ROUTE_WORDS).forEach(([, , , history]) => HISTORIES.add(slugify(history)));


/** Ruta (pathname + query) que corresponde a un estado de pantalla. */
export function pathFor(route, t) {
  if (!route || route.name === 'home') return '/';

  if (route.name === 'tv') return route.slug ? `/tv/${route.slug}` : '/tv';

  if (route.name === 'sagas') {
    if (!route.slug) return '/sagas';
    const params = new URLSearchParams();
    if (route.track) params.set('linea', route.track);
    if (route.order === 'chronological') params.set('orden', 'cronologico');
    if (route.filter && route.filter !== 'all') params.set('filtro', route.filter);
    const query = params.toString();
    return `/sagas/${route.slug}${query ? `?${query}` : ''}`;
  }

  if (route.name === 'collection') return `/${categorySlug(route.media, t)}`;

  if (route.name === 'title' || route.name === 'watch') {
    const item = route.item;
    if (!item) return '/';
    const media = mediaOf(item);
    const slug = slugify(item.title || item.name) || `titulo-${item.id ?? ''}`;
    const base = `/${categorySlug(media, t)}/${slug}`;
    return route.name === 'watch' ? `${base}/watch` : base;
  }

  if (route.name === 'list') return `/${slugify(t('nav.list')) || FALLBACK.list}`;

  if (route.name === 'history') return `/${slugify(t('nav.history')) || FALLBACK.history}`;

  if (route.name === 'search') {
    const params = new URLSearchParams({ q: route.query || '' });
    const filters = route.filters ?? {};
    if (filters.type && filters.type !== 'all') params.set('tipo', filters.type);
    if (filters.audio && filters.audio !== 'all') params.set('audio', filters.audio);
    for (const key of ['genre', 'year', 'rating', 'sort', 'lang']) {
      if (filters[key] && !(key === 'sort' && filters[key] === 'popularity')) params.set(key, filters[key]);
    }
    if (route.smart) params.set('ia', '1');
    return `/buscar?${params}`;
  }

  // Eventos: lista privada y sala con enlace de invitación.
  if (route.name === 'events') return '/eventos';
  if (route.name === 'event') return route.eventId ? `/evento/${route.eventId}` : '/eventos';

  if (route.name === 'notfound') return route.path || '/';

  if (route.name === 'room') {
    const id = route.roomId || '';
    if (!id) return '/';
    const q = new URLSearchParams();
    if (route.token) q.set('s', route.token);
    if (route.exp) q.set('e', String(route.exp));
    const qs = q.toString();
    return qs ? `/sala/${id}?${qs}` : `/sala/${id}`;
  }

  return '/';
}

/** Estado de pantalla a partir de la URL. Nunca rompe el flujo: la app decide. */
export function parsePath(pathname, search, t) {
  const path = String(pathname || '/').replace(/\/+$/, '');
  const params = new URLSearchParams(search || '');

  if (!path || isDownloadsPath(path)) return { name: 'home' };

  if (path === '/buscar') {
    const query = (params.get('q') || '').trim();
    if (!query) return { name: 'home' };
    return {
      name: 'search',
      query,
      smart: params.get('ia') === '1',
      filters: {
        type: params.get('tipo') || 'all',
        audio: params.get('audio') || 'all',
        ...Object.fromEntries(['genre', 'year', 'rating', 'sort', 'lang']
          .filter(key => params.has(key)).map(key => [key, params.get(key)]))
      },
      items: [],
      page: 0,
      totalPages: 1,
      loading: true,
      more: false,
      error: ''
    };
  }

  let parts;
  try {
    parts = path
      .slice(1)
      .split('/')
      .map(part => decodeURIComponent(part))
      .filter(Boolean);
  } catch {
    return { name: 'notfound', path: `${pathname || '/'}${search || ''}` };
  }

  if (!parts.length) return { name: 'home' };

  // /sala/:roomId?s=token (&e=exp opcional, link corto)
  if (slugify(parts[0]) === 'sala' || parts[0].toLowerCase() === 'sala') {
    const roomId = parts[1] || '';
    let token = '';
    let exp = '';
    try {
      const sp = new URLSearchParams(search || window.location.search || '');
      token = sp.get('s') || '';
      exp = sp.get('e') || '';
    } catch {
      token = '';
    }
    return { name: 'room', roomId, token, exp, item: null, loading: true };
  }

  // /eventos (lista) y /evento/<id> (sala con invitación).
  if (parts[0].toLowerCase() === 'eventos') {
    return { name: 'events' };
  }
  if (parts[0].toLowerCase() === 'evento') {
    return { name: 'event', eventId: (parts[1] || '').toLowerCase() };
  }

  const first = slugify(parts[0]);

  if (first === 'sagas' && parts.length <= 2) {
    return {
      name: 'sagas',
      slug: parts[1] ? slugify(parts[1]) : '',
      track: params.get('linea') || '',
      order: params.get('orden') === 'cronologico' ? 'chronological' : 'release',
      filter: params.get('filtro') || 'all'
    };
  }

  if (TV_PATHS.has(first)) {
    return { name: 'tv', slug: parts.length > 1 ? slugify(parts[1]) : '' };
  }

  if (HISTORIES.has(first)) {
    return { name: 'history' };
  }

  if (LISTS.has(first)) {
    return {
      name: 'list',
      title: t('nav.list'),
      subtitle: t('browse.emptyText'),
      items: [],
      page: 1,
      totalPages: 1,
      loading: false,
      more: false,
      error: ''
    };
  }

  const media = CATEGORIES.get(first);
  if (media === 'movie' || media === 'tv') {
    if (parts.length === 1) {
      return {
        name: 'collection',
        media,
        category: 'popular',
        title: t(media === 'tv' ? 'home.series' : 'home.movies'),
        subtitle: t('browse.popular'),
        items: [],
        page: 0,
        totalPages: 1,
        loading: true,
        more: false,
        error: ''
      };
    }
    const slug = slugify(parts[1]);
    if (!slug) return { name: 'notfound', path: `${pathname || '/'}${search || ''}` };
    // ?id=<tmdb> (enlaces de anuncios de estreno): fija el título exacto aunque el
    // nombre se repita (remakes, misma serie en varios años).
    const tmdbId = /^\d{1,10}$/.test(params.get('id') || '') ? Number(params.get('id')) : 0;
    const exact = tmdbId ? { tmdbId } : {};
    // /series/slug/watch → pantalla de reproducción (refresco / link compartido)
    if (parts.length >= 3 && slugify(parts[2]) === 'watch') {
      return { name: 'watch', item: null, media, slug, loading: true, ...exact };
    }
    return { name: 'title', item: null, media, slug, ...exact };
  }

  // Enlace que no corresponde a ninguna pantalla: página 404 (la URL se conserva).
  return { name: 'notfound', path: `${pathname || '/'}${search || ''}` };
}
