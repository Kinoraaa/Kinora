import { useEffect } from 'react';
import { mediaOf, pathFor, slugify } from './routes';
import { channelOgImage, channelPath } from './tv';

/**
 * SEO de la SPA.
 *
 * El backend ya reescribe `<title>`/meta en el HTML de cada ficha (lo que ve
 * Google o un preview de WhatsApp). Este módulo hace lo mismo cuando el usuario
 * navega dentro de la app, para que la pestaña, el historial y los marcadores
 * reflejen el título abierto en vez de quedarse con los de la portada.
 */
export const SITE_URL = 'https://kinora.com.co';
export const SITE_NAME = 'Kinora';

const DEFAULT_TITLE = `${SITE_NAME} — Películas, series y anime online`;
const DEFAULT_DESCRIPTION =
  'Kinora: mira películas, series y anime online en español latino e inglés. Catálogo actualizado, subtítulos y reproducción rápida.';

const upsertMeta = (attribute, key, content) => {
  if (typeof document === 'undefined' || !content) return;
  let node = document.head.querySelector(`meta[${attribute}="${key}"]`);
  if (!node) {
    node = document.createElement('meta');
    node.setAttribute(attribute, key);
    document.head.appendChild(node);
  }
  node.setAttribute('content', content);
};

const upsertCanonical = href => {
  if (typeof document === 'undefined' || !href) return;
  let node = document.head.querySelector('link[rel="canonical"]');
  if (!node) {
    node = document.createElement('link');
    node.setAttribute('rel', 'canonical');
    document.head.appendChild(node);
  }
  node.setAttribute('href', href);
};

// El servidor inyecta los mismos ids: así la app reemplaza su bloque en vez de duplicarlo.
const JSONLD_ID = 'kinora-jsonld-route';
const BREADCRUMB_ID = 'kinora-jsonld-breadcrumb';

const upsertJsonLd = (data, canonical, pending = false) => {
  if (typeof document === 'undefined') return;
  // Las migas del servidor solo valen para la ficha con la que se cargó la página.
  const crumbs = document.getElementById(BREADCRUMB_ID);
  if (crumbs && !pending && !crumbs.textContent.includes(JSON.stringify(canonical))) crumbs.remove();
  // Mientras la ficha carga no hay datos: se conserva el bloque del servidor.
  if (pending) return;
  const previous = document.getElementById(JSONLD_ID);
  if (previous) previous.remove();
  if (!data) return;
  const script = document.createElement('script');
  script.type = 'application/ld+json';
  script.id = JSONLD_ID;
  script.textContent = JSON.stringify(data);
  document.head.appendChild(script);
};

const clip = (text, size = 155) => {
  const clean = String(text || '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!clean) return '';
  if (clean.length <= size) return clean;
  return `${clean.slice(0, size - 1).replace(/[\s,;:.]+$/, '')}…`;
};

/**
 * Aplica las etiquetas de la ruta actual. Devuelve true si encontró contenido
 * propio (ficha) y false si usó los valores por defecto del sitio.
 */
export function applySeo({ route, item, detail, channel, t, locale }) {
  if (typeof document === 'undefined' || !route) return false;

  const tr = (key, vars) => {
    try {
      const value = t?.(key, vars);
      return typeof value === 'string' ? value : '';
    } catch {
      return '';
    }
  };

  let title = DEFAULT_TITLE;
  let description = DEFAULT_DESCRIPTION;
  let canonical = `${SITE_URL}/`;
  let robots = 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1';
  let image = `${SITE_URL}/assets/og-kinora.jpg?v=1`;
  let jsonld = null;
  let ogType = 'website';
  let pending = false;

  if (route.name === 'title' || route.name === 'watch') {
    const target = detail && (!item || detail.id === item.id) ? detail : item || detail || {};
    const name = target.title || target.name || '';
    // El detalle de TMDB no trae `media`: sin mirar la ruta o el item, toda
    // serie salía como Movie y con canonical de /peliculas.
    const media = [target, item, route].some(entry => mediaOf(entry) === 'tv') ? 'tv' : 'movie';
    const year = target.year || (target.release_date || target.first_air_date || '').slice(0, 4);
    const slug = slugify(name) || `titulo-${target.id || ''}`;
    const kind = media === 'tv' ? t?.('home.series') : t?.('home.movies');
    const basePath = `/${slugify(kind) || (media === 'tv' ? 'series' : 'peliculas')}/${slug}`;

    title = name ? `${name}${year ? ` (${year})` : ''} — ${SITE_NAME}` : DEFAULT_TITLE;
    description = clip(target.overview) || tr('seo.titleDesc', { title: name || SITE_NAME });
    canonical = `${SITE_URL}${basePath}`;
    image = target.backdrop || target.poster || image;
    // Portada compuesta por el backend: logo Kinora + degradado azul.
    if (target.id) image = `${SITE_URL}/og/title/${media}/${target.id}.png`;
    if (route.name === 'watch') robots = 'noindex, follow';
    pending = !name;
    ogType = media === 'tv' ? 'video.tv_show' : 'video.movie';

    if (name) {
      jsonld = {
        '@context': 'https://schema.org',
        '@type': media === 'tv' ? 'TVSeries' : 'Movie',
        name,
        url: canonical,
        description: clip(target.overview, 300) || description,
        image,
        inLanguage: ['es', 'en']
      };
      if (year) jsonld.datePublished = String(year);
      // Sin aggregateRating: la nota es de TMDB y Google no acepta valoraciones de otros sitios.
      if (target.id) jsonld.sameAs = `https://www.themoviedb.org/${media === 'tv' ? 'tv' : 'movie'}/${target.id}`;
      if (Array.isArray(target.genres) && target.genres.length) jsonld.genre = target.genres;
    }
  } else if (route.name === 'tv') {
    // Sin canal (slug desconocido o catálogo aún cargando) se usan los textos de la lista.
    const tvChannel = channel;
    if (tvChannel) {
      title = `${tvChannel.name} — ${SITE_NAME}`;
      description = tr('tv.seoDesc', { channel: tvChannel.name }) || DEFAULT_DESCRIPTION;
      canonical = `${SITE_URL}${channelPath(tvChannel)}`;
      image = channelOgImage(tvChannel);
      jsonld = {
        '@context': 'https://schema.org',
        '@type': 'TelevisionChannel',
        name: tvChannel.name,
        url: canonical,
        image,
        ...(tvChannel.language === 'intl' ? {} : { inLanguage: tvChannel.language })
      };
    } else {
      title = `${tr('tv.title')} — ${SITE_NAME}`;
      description = tr('tv.seoDescList') || DEFAULT_DESCRIPTION;
      canonical = `${SITE_URL}${pathFor(route, t)}`;
      if (route.slug) robots = 'noindex, follow';
    }
  } else if (route.name === 'downloads') {
    title = `${tr('download.button')} — ${tr('download.eyebrow')}`;
    description = tr('download.lead');
    canonical = `${SITE_URL}/descarga`;
  } else if (route.name === 'sagas') {
    const name = route.slug ? tr(`sagas.entries.${route.slug}.name`) : '';
    const known = name && !name.startsWith('sagas.entries.');
    title = `${known ? name : tr('sagas.title')} — ${SITE_NAME}`;
    description = known ? tr(`sagas.entries.${route.slug}.description`) : tr('sagas.intro');
    canonical = `${SITE_URL}${pathFor({ name: 'sagas', slug: known ? route.slug : '' }, t)}`;
  } else if (route.name === 'collection') {
    const isSeries = route.media === 'tv';
    const kind = isSeries ? t?.('home.series') : t?.('home.movies');
    const segment = slugify(kind) || (isSeries ? 'series' : 'peliculas');
    title = `${kind} online — ${SITE_NAME}`;
    description = isSeries ? tr('seo.seriesDesc') : tr('seo.moviesDesc');
    canonical = `${SITE_URL}/${segment}`;
  } else if (route.name === 'search') {
    title = `${tr('search.resultsFor', { q: route.query || '' })} — ${SITE_NAME}`;
    description = tr('seo.homeDesc') || DEFAULT_DESCRIPTION;
    canonical = `${SITE_URL}/buscar?q=${encodeURIComponent(route.query || '')}`;
    robots = 'noindex, follow';
  } else if (route.name === 'list' || route.name === 'history') {
    title = `${route.name === 'list' ? t?.('nav.list') : t?.('nav.history')} — ${SITE_NAME}`;
    description = tr('seo.homeDesc') || DEFAULT_DESCRIPTION;
    const path = pathFor(route, t);
    if (path) canonical = `${SITE_URL}${path}`;
    robots = 'noindex, follow';
  } else if (route.name === 'notfound') {
    // Enlace roto: no se indexa ni se toma como copia de la portada.
    title = `${tr('notFound.title') || 'Página no encontrada'} — ${SITE_NAME}`;
    description = tr('seo.homeDesc') || DEFAULT_DESCRIPTION;
    canonical = `${SITE_URL}/`;
    robots = 'noindex, follow';
  } else if (route.name === 'room') {
    // Las salas llevan un token privado en la URL: nunca deben indexarse.
    title = `${t?.('room.title') || 'Kinora'} — ${SITE_NAME}`;
    description = tr('seo.homeDesc') || DEFAULT_DESCRIPTION;
    canonical = `${SITE_URL}/`;
    robots = 'noindex, nofollow';
  } else {
    description = tr('seo.homeDesc') || DEFAULT_DESCRIPTION;
  }

  document.title = title;
  upsertMeta('name', 'description', description);
  upsertMeta('name', 'robots', robots);
  upsertMeta('property', 'og:title', title);
  upsertMeta('property', 'og:description', description);
  upsertMeta('property', 'og:url', canonical);
  upsertMeta('property', 'og:image', image);
  upsertMeta('property', 'og:type', ogType);
  upsertMeta('property', 'og:locale', locale || 'es_LA');
  upsertMeta('name', 'twitter:title', title);
  upsertMeta('name', 'twitter:description', description);
  upsertMeta('name', 'twitter:image', image);
  upsertCanonical(canonical);
  upsertJsonLd(jsonld, canonical, pending);
  return true;
}

/** Hook: reaplica el SEO cuando cambian ruta, ficha o idioma. */
export function useRouteSeo({ route, item, detail, channel, t, locale }) {
  useEffect(() => {
    applySeo({ route, item, detail, channel, t, locale });
  }, [route, item, detail, channel, t, locale]);
}
