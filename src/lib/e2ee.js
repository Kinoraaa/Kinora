// Cifrado de extremo a extremo de las salas privadas.
//
// La clave (AES-GCM de 256 bits) la genera el anfitrión en su navegador y viaja
// en el #fragmento del enlace de invitación: el navegador nunca manda el
// fragmento al servidor, así que ni la VM ni Cloudflare pueden leer los
// mensajes ni manipular la señalización de voz (las huellas DTLS del SDP van
// dentro del sobre cifrado y autenticado).

const PREFIX = 'e2e1:';
const STORE = 'kinora:e2e:';
const KEEP_MS = 24 * 3600 * 1000;
const cache = new Map();

const b64url = bytes => {
  let bin = '';
  bytes.forEach(b => {
    bin += String.fromCharCode(b);
  });
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
};

const unb64url = text => {
  const norm = String(text).replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(norm + '='.repeat((4 - (norm.length % 4)) % 4));
  return Uint8Array.from(bin, c => c.charCodeAt(0));
};

export const e2eeSupported = () =>
  typeof window !== 'undefined' && Boolean(window.crypto?.subtle) && window.isSecureContext !== false;

export function newRoomKey() {
  return b64url(window.crypto.getRandomValues(new Uint8Array(32)));
}

export function saveRoomKey(roomId, key) {
  if (!roomId || !key) return;
  try {
    localStorage.setItem(STORE + roomId.toLowerCase(), JSON.stringify({ k: key, exp: Date.now() + KEEP_MS }));
  } catch {
    /* sin almacenamiento la clave solo vive en el enlace */
  }
}

export function roomKey(roomId) {
  if (!roomId) return '';
  const id = STORE + String(roomId).toLowerCase();
  try {
    const raw = JSON.parse(localStorage.getItem(id) || 'null');
    if (raw?.k && raw.exp > Date.now()) return raw.k;
    if (raw) localStorage.removeItem(id);
  } catch {
    /* ignore */
  }
  return '';
}

/** Fragmento para los enlaces de invitación: #k=<sala>.<clave>. */
export function keyFragment(roomId) {
  const key = roomKey(roomId);
  return key ? `#k=${roomId}.${key}` : '';
}

/**
 * Lee la clave del enlace con el que se abrió la página, la guarda y la quita
 * de la barra de direcciones (para que no se filtre en capturas ni al copiar).
 */
export function captureKeyFromHash() {
  if (typeof window === 'undefined') return;
  const match = /(?:^#|&)k=([A-Za-z0-9]+)\.([A-Za-z0-9_-]{43})(?:&|$)/.exec(window.location.hash || '');
  if (!match) return;
  saveRoomKey(match[1], match[2]);
  try {
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search);
  } catch {
    /* ignore */
  }
}

async function cryptoKey(key) {
  if (!cache.has(key)) {
    cache.set(
      key,
      window.crypto.subtle.importKey('raw', unb64url(key), { name: 'AES-GCM' }, false, ['encrypt', 'decrypt'])
    );
  }
  return cache.get(key);
}

export const isSealed = value => typeof value === 'string' && value.startsWith(PREFIX);

export async function seal(key, value) {
  const iv = window.crypto.getRandomValues(new Uint8Array(12));
  const data = new TextEncoder().encode(JSON.stringify(value));
  const ct = new Uint8Array(await window.crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await cryptoKey(key), data));
  const out = new Uint8Array(iv.length + ct.length);
  out.set(iv);
  out.set(ct, iv.length);
  return PREFIX + b64url(out);
}

/** Devuelve el objeto descifrado o null si la clave no corresponde o fue alterado. */
export async function unseal(key, value) {
  if (!key || !isSealed(value)) return null;
  try {
    const raw = unb64url(value.slice(PREFIX.length));
    const plain = await window.crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: raw.slice(0, 12) },
      await cryptoKey(key),
      raw.slice(12)
    );
    return JSON.parse(new TextDecoder().decode(plain));
  } catch {
    return null;
  }
}

// ── Códigos de invitación ────────────────────────────────────────────────
// ABCDE-FGHJK: las 4 primeras letras sirven para encontrar la sala; las 6
// restantes nunca salen del navegador. De ellas se derivan (PBKDF2) un
// verificador para el servidor y la clave que envuelve la clave de la sala.
const CODE_ALPHA = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const CODE_LEN = 10;
const enc = new TextEncoder();

export function newInviteCode() {
  const raw = Array.from(window.crypto.getRandomValues(new Uint8Array(CODE_LEN)), b => CODE_ALPHA[b & 31]).join('');
  return `${raw.slice(0, 5)}-${raw.slice(5)}`;
}

/** Código limpio (10 caracteres válidos) o '' si no tiene el formato. */
export function normalizeInviteCode(text) {
  const raw = [...String(text || '').toUpperCase()].filter(c => CODE_ALPHA.includes(c)).join('');
  return raw.length === CODE_LEN ? raw : '';
}

async function inviteSecrets(code) {
  const raw = normalizeInviteCode(code);
  if (!raw) return null;
  const lookup = raw.slice(0, 4);
  const subtle = window.crypto.subtle;
  const base = await subtle.importKey('raw', enc.encode(raw.slice(4)), 'PBKDF2', false, ['deriveBits']);
  const bits = new Uint8Array(
    await subtle.deriveBits(
      { name: 'PBKDF2', hash: 'SHA-256', salt: enc.encode(`kinora-room:${lookup}`), iterations: 250000 },
      base,
      512
    )
  );
  const wrap = await subtle.importKey('raw', bits.slice(0, 32), { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);
  return { code: lookup, verifier: b64url(bits.slice(32)), wrap };
}

/** Datos para registrar el código: { code, verifier, blob }. */
export async function sealInvite(code, roomId, key) {
  const s = await inviteSecrets(code);
  if (!s || !roomId || !key) return null;
  const iv = window.crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(
    await window.crypto.subtle.encrypt(
      { name: 'AES-GCM', iv, additionalData: enc.encode(String(roomId).toLowerCase()) },
      s.wrap,
      unb64url(key)
    )
  );
  const out = new Uint8Array(iv.length + ct.length);
  out.set(iv);
  out.set(ct, iv.length);
  return { code: s.code, verifier: s.verifier, blob: b64url(out) };
}

/** { code, verifier, open(roomId, blob) → clave o '' } para unirse con un código. */
export async function inviteLogin(code) {
  const s = await inviteSecrets(code);
  if (!s) return null;
  const open = async (roomId, blob) => {
    try {
      const raw = unb64url(blob);
      const plain = await window.crypto.subtle.decrypt(
        { name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: enc.encode(String(roomId).toLowerCase()) },
        s.wrap,
        raw.slice(12)
      );
      return b64url(new Uint8Array(plain));
    } catch {
      return '';
    }
  };
  return { code: s.code, verifier: s.verifier, open };
}
