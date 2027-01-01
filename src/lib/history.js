/** Historial y progreso de reproducción (solo usuarios con sesión). La copia de la cuenta va en historySync.js. */

import { STREAM_LANG_CODES } from './audioLangs.js';
import { dropCachedSubs } from './subCache.js';

const PREFIX = 'kinora:history:';
const CLEARED = 'kinora:history-cleared:';
const MAX_ENTRIES = 200;
// Desde aquí ya solo quedan los créditos.
const DONE = 0.92;

// Diferencia con el reloj del servidor: con la hora del equipo mal puesta, lo visto
// después de borrar el historial parecía anterior al borrado.
let clockOffset = 0;
export const setClockOffset = ms => { clockOffset = Number.isFinite(ms) ? ms : 0; };
const now = () => Date.now() + clockOffset;

function storageKey(userId) {
  return `${PREFIX}${String(userId || '').trim()}`;
}

function readAll(userId) {
  if (!userId || typeof window === 'undefined') return [];
  try {
    const raw = window.localStorage.getItem(storageKey(userId));
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(e => e && e.id);
  } catch {
    return [];
  }
}

function writeAll(userId, entries) {
  if (!userId || typeof window === 'undefined') return;
  const save = count => window.localStorage.setItem(storageKey(userId), JSON.stringify(entries.slice(0, count)));
  try {
    save(MAX_ENTRIES);
  } catch {
    // Sin sitio: antes se perdía en silencio y «Seguir viendo» se quedaba congelado.
    dropCachedSubs();
    try {
      save(MAX_ENTRIES);
    } catch {
      try {
        save(20);
      } catch {
        /* almacenamiento bloqueado: queda la copia de la cuenta */
      }
    }
  }
}

// La temporada 0 son los especiales: no es la 1.
const seasonOf = value => (value === null || value === undefined || !Number.isInteger(Number(value)) ? 1 : Number(value));
const newestFirst = (a, b) => (b.updatedAt || 0) - (a.updatedAt || 0);

export function historyEntryKey(entry) {
  const media = entry?.media === 'tv' ? 'tv' : 'movie';
  if (media === 'tv') {
    return `tv:${entry.id}:s${seasonOf(entry.season)}:e${entry.episode || 1}`;
  }
  return `movie:${entry.id}`;
}

/** Entradas ordenadas por última vez (más reciente primero). */
export function listHistory(userId) {
  return readAll(userId).sort(newestFirst);
}

const ratioOf = entry => {
  const duration = Number(entry.duration) || 0;
  return duration > 0 ? (Number(entry.currentTime) || 0) / duration : 0;
};
const finished = entry => ratioOf(entry) >= DONE;
const underway = entry => Number(entry.duration) >= 60 && Number(entry.currentTime) >= 15 && ratioOf(entry) >= 0.03;

/** El episodio que toca después de `entry`, con el minuto si ya se había empezado. */
function following(entry, history) {
  const { next } = entry;
  if (entry.media !== 'tv' || !next?.episode) return null;
  const key = historyEntryKey({ ...entry, ...next });
  const seen = history.find(other => historyEntryKey(other) === key);
  const resume = seen && !finished(seen) ? seen : null;
  return {
    ...entry,
    season: next.season,
    episode: next.episode,
    episodeName: next.name || '',
    currentTime: resume?.currentTime || 0,
    duration: resume?.duration || 0,
    next: seen?.next,
  };
}

/**
 * Seguir viendo: una entrada por título, la última que se vio. Si ese episodio se
 * terminó, toca el siguiente; antes salía cualquier episodio viejo a medio ver.
 */
export function listContinueWatching(userId) {
  const history = listHistory(userId);
  const titles = new Map();
  for (const entry of history) {
    const key = `${entry.media === 'tv' ? 'tv' : 'movie'}:${entry.id}`;
    const group = titles.get(key);
    if (group) group.count += 1;
    else titles.set(key, { latest: entry, count: 1 });
  }
  return Array.from(titles.values(), ({ latest, count }) => {
    if (finished(latest)) return following(latest, history);
    return underway(latest) || (latest.media === 'tv' && count > 1) ? latest : null;
  }).filter(Boolean);
}

/** Temporada y episodio por los que va la cuenta en una serie, o null si no la ha empezado o ya la acabó. */
export function resumePoint(userId, id) {
  const history = listHistory(userId);
  const latest = history.find(entry => entry.media === 'tv' && String(entry.id) === String(id));
  if (!latest) return null;
  const entry = finished(latest) ? following(latest, history) || (latest.next === null ? null : latest) : latest;
  return entry && { season: seasonOf(entry.season), episode: entry.episode || 1 };
}

/** Idioma con el que se vio por última vez este título. */
export function lastAudioLang(userId, { id, media }) {
  return listHistory(userId).find(entry => entry.media === media && String(entry.id) === String(id) && entry.audioLang)?.audioLang;
}

export function getProgress(userId, { id, media, season = 1, episode = 1 }) {
  if (!userId || !id) return null;
  const key = historyEntryKey({ id, media, season, episode });
  return readAll(userId).find(e => historyEntryKey(e) === key) || null;
}

/**
 * Upsert progreso + metadatos de ficha. Devuelve la entrada guardada.
 * No escribe si no hay userId (invitados no tienen historial).
 * `next` es el episodio siguiente: null si era el último, sin valor si no se sabe.
 */
export function saveProgress(userId, payload) {
  if (!userId || !payload?.id) return null;
  const media = payload.media === 'tv' ? 'tv' : 'movie';
  const entry = {
    id: payload.id,
    media,
    title: payload.title || '',
    poster: payload.poster || '',
    backdrop: payload.backdrop || '',
    year: payload.year || null,
    kind: payload.kind || media,
    season: media === 'tv' ? seasonOf(payload.season) : null,
    episode: media === 'tv' ? Number(payload.episode) || 1 : null,
    episodeName: payload.episodeName || '',
    currentTime: Math.max(0, Number(payload.currentTime) || 0),
    duration: Math.max(0, Number(payload.duration) || 0),
    updatedAt: now(),
  };
  if (media === 'tv' && payload.next !== undefined) entry.next = payload.next;
  if (entry.duration > 0 && entry.currentTime / entry.duration >= 0.95) {
    // Casi terminado: se queda en historial pero no en "seguir viendo"
    entry.currentTime = entry.duration;
  }
  const key = historyEntryKey(entry);
  const entries = readAll(userId);
  const previous = entries.find(e => historyEntryKey(e) === key);
  const lang = STREAM_LANG_CODES.includes(payload.audioLang) ? payload.audioLang : previous?.audioLang;
  if (STREAM_LANG_CODES.includes(lang)) entry.audioLang = lang;
  const rest = entries.filter(e => historyEntryKey(e) !== key);
  writeAll(userId, [entry, ...rest]);
  return entry;
}

/** Borra el historial y devuelve el momento, para borrar también el de la cuenta. */
export function clearHistory(userId) {
  if (!userId || typeof window === 'undefined') return 0;
  const at = now();
  try {
    window.localStorage.removeItem(storageKey(userId));
    window.localStorage.setItem(`${CLEARED}${userId}`, String(at));
  } catch {
    /* ignore */
  }
  return at;
}

export function clearedAt(userId) {
  try {
    return Number(window.localStorage.getItem(`${CLEARED}${userId}`)) || 0;
  } catch {
    return 0;
  }
}

/**
 * Junta el historial de la cuenta con el de este equipo: de cada episodio gana lo más
 * reciente y nada anterior al último borrado vuelve. `missing` es lo que la cuenta no tiene.
 */
export function mergeHistory(userId, remote = [], cleared = 0) {
  const local = readAll(userId);
  const merged = new Map();
  const missing = new Map();
  for (const entry of local) {
    if ((entry.updatedAt || 0) <= cleared) continue;
    const key = historyEntryKey(entry);
    merged.set(key, entry);
    missing.set(key, entry);
  }
  let changed = merged.size !== local.length;
  for (const entry of remote) {
    if (!entry?.id || (entry.updatedAt || 0) <= cleared) continue;
    const key = historyEntryKey(entry);
    const mine = merged.get(key);
    if (mine && mine.updatedAt > entry.updatedAt) continue;
    missing.delete(key);
    if (mine?.updatedAt === entry.updatedAt) continue;
    merged.set(key, entry);
    changed = true;
  }
  if (changed) writeAll(userId, [...merged.values()].sort(newestFirst));
  return { changed, missing: [...missing.values()].sort(newestFirst).slice(0, MAX_ENTRIES) };
}
