/** Historial y progreso de reproducción (solo usuarios con sesión). */

import { STREAM_LANG_CODES } from './audioLangs.js';

const PREFIX = 'kinora:history:';
const MAX_ENTRIES = 80;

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
  try {
    window.localStorage.setItem(storageKey(userId), JSON.stringify(entries.slice(0, MAX_ENTRIES)));
  } catch {
    /* storage full / blocked */
  }
}

export function historyEntryKey(entry) {
  const media = entry?.media === 'tv' ? 'tv' : 'movie';
  if (media === 'tv') {
    return `tv:${entry.id}:s${entry.season || 1}:e${entry.episode || 1}`;
  }
  return `movie:${entry.id}`;
}

/** Entradas ordenadas por última vez (más reciente primero). */
export function listHistory(userId) {
  return readAll(userId).sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
}

/**
 * Seguir viendo: progreso entre ~3 % y ~92 %, con duración conocida.
 */
export function listContinueWatching(userId) {
  return listHistory(userId).filter(e => {
    const d = Number(e.duration) || 0;
    const t = Number(e.currentTime) || 0;
    if (d < 60 || t < 15) return false;
    const ratio = t / d;
    return ratio >= 0.03 && ratio < 0.92;
  });
}

export function getProgress(userId, { id, media, season = 1, episode = 1 }) {
  if (!userId || !id) return null;
  const key = historyEntryKey({ id, media, season, episode });
  return readAll(userId).find(e => historyEntryKey(e) === key) || null;
}

/**
 * Upsert progreso + metadatos de ficha.
 * No escribe si no hay userId (invitados no tienen historial).
 */
export function saveProgress(userId, payload) {
  if (!userId || !payload?.id) return;
  const media = payload.media === 'tv' ? 'tv' : 'movie';
  const entry = {
    id: payload.id,
    media,
    title: payload.title || '',
    poster: payload.poster || '',
    backdrop: payload.backdrop || '',
    year: payload.year || null,
    kind: payload.kind || media,
    season: media === 'tv' ? Number(payload.season) || 1 : null,
    episode: media === 'tv' ? Number(payload.episode) || 1 : null,
    episodeName: payload.episodeName || '',
    currentTime: Math.max(0, Number(payload.currentTime) || 0),
    duration: Math.max(0, Number(payload.duration) || 0),
    updatedAt: Date.now(),
  };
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
}

export function clearHistory(userId) {
  if (!userId || typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(storageKey(userId));
  } catch {
    /* ignore */
  }
}
