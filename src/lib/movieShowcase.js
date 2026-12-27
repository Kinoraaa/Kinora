// Lo que decide qué se ve en la portada de Películas y de Series (MoviesView.jsx), sin tocar el DOM.
import { isUpcoming } from './release.js';

/** Géneros de la portada, en orden, con la silueta que identifica a cada uno. */
export const GENRE_SHAPES = [
  [28, 'slash'], [878, 'planet'], [35, 'smile'], [12, 'arch'], [27, 'claw'], [10749, 'leaf'],
  [16, 'blob'], [53, 'capsule'], [14, 'drop'], [80, 'slash'], [10751, 'arch'], [18, 'capsule']
];

/** Series tiene sus propios géneros en TMDB; las siluetas siguen el mismo orden. */
export const TV_GENRE_SHAPES = [
  [10759, 'slash'], [10765, 'planet'], [35, 'smile'], [10751, 'arch'], [9648, 'claw'], [18, 'leaf'],
  [16, 'blob'], [80, 'capsule'], [10764, 'drop'], [99, 'slash'], [37, 'arch'], [10768, 'capsule']
];

const HORROR = 27;

// Alfabetos propios: en el resto de idiomas un título sin traducir no se puede leer.
const OWN_SCRIPT = new Set(['ar', 'hi', 'ja', 'ko', 'ru', 'zh']);

/** ¿Quien usa la página en `locale` puede leer este título? */
export const readable = (item, locale) => OWN_SCRIPT.has(locale) || /[A-Za-zÀ-ɏ0-9]/.test(item?.title || '');

/** Títulos sin repetir y con las dos imágenes: en la portada un hueco se nota mucho. */
export function withArt(items = []) {
  const seen = new Set();
  return items.filter(item => {
    if (!item?.id || !item.title || !item.poster || !item.backdrop || seen.has(item.id)) return false;
    seen.add(item.id);
    return true;
  });
}

/** Tiras de la portada: primero lo que ya se puede ver. */
export function heroPicks(items, limit = 6) {
  const ready = withArt(items);
  return [...ready.filter(item => !isUpcoming(item.date)), ...ready.filter(item => isUpcoming(item.date))].slice(0, limit);
}

const PATTERN = ['wide', 'pair', 'tall', 'pair', 'tall', 'tall'];

/** Reparte los títulos en bloques de distinto tamaño: grande, pareja apilada o póster. */
export function mosaic(items) {
  const rows = withArt(items);
  const blocks = [];
  for (let at = 0, step = 0; at < rows.length; step += 1) {
    let shape = PATTERN[step % PATTERN.length];
    // Una pareja a medias dejaría un agujero en la esquina.
    if (shape === 'pair' && at + 1 >= rows.length) shape = 'tall';
    const size = shape === 'pair' ? 2 : 1;
    blocks.push({ shape, items: rows.slice(at, at + size) });
    at += size;
  }
  return blocks;
}

/** Un fondo distinto por género; sin ninguno, la silueta va en color liso. */
export function genreTiles(genres = [], pool = [], parental = false, shapes = GENRE_SHAPES) {
  const names = new Map(genres.map(genre => [Number(genre.id), genre.name]));
  const rows = withArt(pool);
  const used = new Set();
  return shapes.filter(([id]) => names.has(id) && !(parental && id === HORROR)).map(([id, shape]) => {
    const cover = rows.find(item => !used.has(item.id) && item.genre_ids?.includes(id));
    if (cover) used.add(cover.id);
    return { id, shape, name: names.get(id), image: cover?.backdrop ?? '' };
  });
}

/** `count` elementos que cambian cada día y son los mismos para todo el mundo. */
export function dailyPicks(list, count, day = Math.floor(Date.now() / 864e5)) {
  if (list.length <= count) return list;
  const start = (day * count) % list.length;
  return Array.from({ length: count }, (_, index) => list[(start + index) % list.length]);
}

/** Minutos que faltan y avance (0-1) de una película a medias. */
export function resumeState(entry) {
  const duration = Number(entry?.duration) || 0;
  const time = Math.min(duration, Math.max(0, Number(entry?.currentTime) || 0));
  return { minutes: Math.max(1, Math.round((duration - time) / 60)), progress: duration ? time / duration : 0 };
}

/** Seguir viendo dentro de una ficha: una entrada por título (el último episodio) y primero el que está abierto. */
export function resumeList(entries = [], current = null, limit = 12) {
  const keyOf = entry => `${entry?.media === 'tv' ? 'tv' : 'movie'}:${entry?.id}`;
  const seen = new Set();
  const rows = entries.filter(entry => !seen.has(keyOf(entry)) && seen.add(keyOf(entry)));
  const here = keyOf(current);
  return [...rows.filter(entry => keyOf(entry) === here), ...rows.filter(entry => keyOf(entry) !== here)].slice(0, limit);
}
