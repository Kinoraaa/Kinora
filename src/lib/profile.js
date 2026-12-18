import { useEffect, useState } from 'react';
import { requestAchievementCheck } from './achievements';
import { isSafeImageName } from './imageName.js';

export const BADGES = ['pioneer', 'veteran', 'mythic'];
const MAX_FAVORITES = 100;

/** Clase de color del nombre según el logro de llegada. */
export const nameClass = badge => (BADGES.includes(badge) ? `name--${badge}` : '');

/** Fuentes para el nombre (Google Fonts: solo se descargan si alguien las usa). */
export const NAME_FONTS = {
  pacifico: { family: "'Pacifico', cursive", label: 'Pacifico' },
  bungee: { family: "'Bungee', system-ui", label: 'Bungee' },
  lobster: { family: "'Lobster', cursive", label: 'Lobster' },
  press: { family: "'Press Start 2P', monospace", label: 'Retro 8-bit', scale: 0.72 },
  marker: { family: "'Permanent Marker', cursive", label: 'Marker' },
  bangers: { family: "'Bangers', system-ui", label: 'Bangers', spacing: '0.04em' },
  righteous: { family: "'Righteous', system-ui", label: 'Righteous' }
};

const FONTS_HREF =
  'https://fonts.googleapis.com/css2?family=Bangers&family=Bungee&family=Lobster&family=Pacifico' +
  '&family=Permanent+Marker&family=Press+Start+2P&family=Righteous&display=swap';
const loadedCss = new Set();

function loadCss(href) {
  if (loadedCss.has(href) || typeof document === 'undefined') return;
  loadedCss.add(href);
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = href;
  document.head.appendChild(link);
}

/** Fuentes para "Sobre mí": legibles en párrafos, con carácter. */
export const BIO_FONTS = {
  lora: { family: "'Lora', serif", label: 'Lora' },
  playfair: { family: "'Playfair Display', serif", label: 'Playfair' },
  dancing: { family: "'Dancing Script', cursive", label: 'Dancing Script', scale: 1.22 },
  caveat: { family: "'Caveat', cursive", label: 'Caveat', scale: 1.3 },
  kalam: { family: "'Kalam', cursive", label: 'Kalam', scale: 1.04 },
  comfortaa: { family: "'Comfortaa', system-ui", label: 'Comfortaa' },
  mono: { family: "'Space Mono', monospace", label: 'Space Mono', scale: 0.92 }
};

const BIO_HREF =
  'https://fonts.googleapis.com/css2?family=Caveat:wght@400;700&family=Comfortaa:wght@400;700' +
  '&family=Dancing+Script:wght@400;700&family=Kalam:wght@400;700&family=Lora:ital,wght@0,400;0,700;1,400' +
  '&family=Playfair+Display:ital,wght@0,400;0,700;1,400&family=Space+Mono:ital,wght@0,400;0,700;1,400&display=swap';

const BADGE_HREF =
  'https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@1,500;1,600;1,700&display=swap';

/** Tipografía de los logros (serif cursiva). */
export const loadBadgeFont = () => loadCss(BADGE_HREF);

/** Estilo inline de la bio según la fuente elegida. */
export function bioStyle(font) {
  const def = BIO_FONTS[font];
  if (!def) return undefined;
  loadCss(BIO_HREF);
  return {
    fontFamily: def.family,
    ...(def.scale ? { fontSize: `${(13.5 * def.scale).toFixed(1)}px` } : {})
  };
}

/** True si el color de la tarjeta es claro y el texto debe ir oscuro. */
export function cardIsLight(hex) {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex || '');
  if (!m) return false;
  const [r, g, b] = m.slice(1).map(x => {
    const c = parseInt(x, 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.32;
}

/** Estilo inline del nombre según la fuente elegida. */
export function nameStyle(font) {
  const def = NAME_FONTS[font];
  if (!def) return undefined;
  loadCss(FONTS_HREF);
  return {
    fontFamily: def.family,
    fontWeight: 400,
    ...(def.scale ? { fontSize: `${def.scale}em` } : {}),
    ...(def.spacing ? { letterSpacing: def.spacing } : {})
  };
}

/** Perfil propio en memoria: lo comparten el panel y los botones de favoritas. */
let mine = null;
let pending = null;
const listeners = new Set();

const emit = () => listeners.forEach(fn => fn(mine));

export const openProfile = (target = {}) =>
  window.dispatchEvent(new CustomEvent('kinora:profile', { detail: target }));

export async function fetchProfile({ username = '', me = false, id = '' } = {}) {
  // `id` lo usa el panel de moderación (solo admin) para cuentas sin @usuario.
  const query = me ? 'me=1' : id ? `id=${encodeURIComponent(id)}` : `u=${encodeURIComponent(username)}`;
  const res = await fetch(`/api/profile?${query}`, { credentials: 'same-origin', cache: 'no-store' });
  const data = await res.json().catch(() => null);
  if (!res.ok || !data?.ok) throw new Error(data?.error || 'not_found');
  if (data.profile.mine) {
    mine = data.profile;
    emit();
  }
  return data.profile;
}

export function loadMine() {
  if (mine) return Promise.resolve(mine);
  pending ||= fetchProfile({ me: true }).finally(() => {
    pending = null;
  });
  return pending;
}

export async function saveProfile(patch) {
  const res = await fetch('/api/profile', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch)
  });
  const data = await res.json().catch(() => null);
  if (!res.ok || !data?.ok) throw new Error(data?.error || 'generic');
  mine = data.profile;
  emit();
  window.dispatchEvent(new Event('kinora:identity-changed'));
  if (patch?.favorites) requestAchievementCheck();
  return mine;
}

export const resetMine = () => {
  mine = null;
  emit();
};

export function useMyProfile(userId) {
  const [profile, setProfile] = useState(mine);
  useEffect(() => {
    listeners.add(setProfile);
    if (userId) loadMine().catch(() => {});
    return () => listeners.delete(setProfile);
  }, [userId]);
  return userId ? profile : null;
}

const favKey = item => `${item?.media === 'tv' ? 'tv' : 'movie'}:${Number(item?.id)}`;

export const isFavorite = (profile, item) =>
  Boolean(profile?.favorites?.some(fav => favKey(fav) === favKey(item)));

export async function toggleFavorite(item) {
  const profile = await loadMine();
  const list = profile.favorites || [];
  const key = favKey(item);
  const next = list.some(fav => favKey(fav) === key)
    ? list.filter(fav => favKey(fav) !== key)
    : [
        { media: item.media === 'tv' ? 'tv' : 'movie', id: Number(item.id), title: item.title || item.name || '', poster: item.poster || '' },
        ...list
      ].slice(0, MAX_FAVORITES);
  return saveProfile({ favorites: next });
}

const TARGET_BYTES = { avatar: 45_000, banner: 120_000 };
const SIZES = { avatar: [256, 256], banner: [1200, 800] };

const dataBytes = url => Math.ceil(((url.length - url.indexOf(',') - 1) * 3) / 4);

async function decode(file) {
  if (window.createImageBitmap) {
    try {
      return await createImageBitmap(file, { imageOrientation: 'from-image' });
    } catch {
      /* formato que createImageBitmap no soporta: se intenta con <img> */
    }
  }
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('bad_image'));
    };
    img.src = url;
  });
}

/**
 * Recorta y comprime en el navegador: aunque suban una foto de 30 MB, a la VM
 * solo llega un WebP de ~45 KB (foto) o ~120 KB (banner).
 */
export async function shrinkImage(file, kind) {
  if (file?.type === 'image/gif' || /\.gif$/i.test(file?.name || '')) throw new Error('gif_giphy_only');
  if (!file || !/^image\//.test(file.type) || file.size > 40_000_000) throw new Error('bad_image');
  if (file.name && !isSafeImageName(file.name)) throw new Error('bad_image');
  const [maxWidth, maxHeight] = SIZES[kind];
  const img = await decode(file);
  const iw = img.width || img.naturalWidth;
  const ih = img.height || img.naturalHeight;
  if (!iw || !ih) throw new Error('bad_image');
  const scale = kind === 'avatar' ? Math.max(maxWidth / iw, maxHeight / ih) : Math.min(1, maxWidth / iw, maxHeight / ih);
  const width = kind === 'avatar' ? maxWidth : Math.max(1, Math.round(iw * scale));
  const height = kind === 'avatar' ? maxHeight : Math.max(1, Math.round(ih * scale));
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(img, (width - iw * scale) / 2, (height - ih * scale) / 2, iw * scale, ih * scale);
  img.close?.();
  const webp = canvas.toDataURL('image/webp', 0.8).startsWith('data:image/webp');
  const type = webp ? 'image/webp' : 'image/jpeg';
  let out = '';
  for (const quality of [0.82, 0.72, 0.62, 0.5, 0.4]) {
    out = canvas.toDataURL(type, quality);
    if (dataBytes(out) <= TARGET_BYTES[kind]) break;
  }
  canvas.width = canvas.height = 0;
  return out;
}

let watchedSync = null;

function postWatched(body) {
  return fetch('/api/profile/watched', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  }).then(response => response.ok).catch(() => false);
}

function accountWatchedSync(userId) {
  if (!watchedSync || watchedSync.userId !== userId) {
    watchedSync = { userId, synced: new Map(), pending: null };
  }
  return watchedSync;
}

function queueWatched(state, body) {
  const send = () => state === watchedSync && postWatched(body);
  const pending = state.pending ? state.pending.then(send) : Promise.resolve(send());
  state.pending = pending;
  pending.then(() => {
    if (state.pending === pending) state.pending = null;
  });
  return pending;
}

export function waitForWatchedSync(userId) {
  return watchedSync?.userId === userId ? watchedSync?.pending : null;
}

/** Sube el historial local. Una reproducción nueva puede actualizar la fecha de un título conocido. */
export function syncWatched(userId, entries, { refresh = false } = {}) {
  const state = accountWatchedSync(userId);
  if (!userId) return Promise.resolve(false);
  const fresh = [];
  for (const e of Array.isArray(entries) ? entries : [entries]) {
    if (!e?.id) continue;
    const media = e.media === 'tv' ? 'tv' : 'movie';
    const id = Number(e.id);
    const key = `${media}:${id}`;
    if (!Number.isSafeInteger(id) || id <= 0 || (!refresh && state.synced.has(key))) continue;
    const at = Math.floor((Number(e.updatedAt) || Date.now()) / 1000);
    const item = { media, id, title: e.title || '', poster: e.poster || '', at };
    state.synced.set(key, item);
    fresh.push(item);
    if (fresh.length === 80) break;
  }
  if (!fresh.length) return state.pending ?? Promise.resolve(true);
  return queueWatched(state, { items: fresh }).then(ok => {
    if (!ok) {
      for (const item of fresh) {
        const key = `${item.media}:${item.id}`;
        if (state.synced.get(key) === item) state.synced.delete(key);
      }
    }
    return ok;
  });
}

export function clearWatched(userId) {
  const state = accountWatchedSync(userId);
  state.synced.clear();
  return queueWatched(state, { items: [], clear: true });
}
