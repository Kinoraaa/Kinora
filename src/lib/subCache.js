/** Caché de subtítulos en localStorage (por dispositivo). */
const PREFIX = 'kinora:sub:v1:';
// El navegador da unos 5 millones de caracteres para todo el sitio. Con 80 subtítulos
// se llenaba y el historial dejaba de guardarse sin avisar.
const MAX_ENTRIES = 12;
const MAX_TOTAL = 1_200_000;
const MAX_CHARS = 450_000; // ~ recorte por entrada muy grande

function storageKey(fileId) {
  return `${PREFIX}${fileId}`;
}

export function getCachedSub(fileId) {
  try {
    const raw = localStorage.getItem(storageKey(fileId));
    if (!raw) return null;
    const data = JSON.parse(raw);
    if (!data?.vtt) return null;
    return data;
  } catch {
    return null;
  }
}

export function setCachedSub(fileId, { vtt, label, language }) {
  const value = JSON.stringify({
    vtt: (vtt || '').slice(0, MAX_CHARS),
    label: label || '',
    language: language || '',
    ts: Date.now(),
  });
  try {
    prune(value.length);
    localStorage.setItem(storageKey(fileId), value);
  } catch {
    // Sin sitio: los subtítulos se vuelven a pedir, así que se dejan de guardar.
    dropCachedSubs();
  }
}

/** Borra los subtítulos guardados para dejar sitio a lo que no se puede recuperar. */
export function dropCachedSubs() {
  try {
    subKeys().forEach(key => localStorage.removeItem(key));
  } catch {
    /* almacenamiento bloqueado */
  }
}

function subKeys() {
  const keys = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (key?.startsWith(PREFIX)) keys.push(key);
  }
  return keys;
}

/** Quita los más antiguos hasta que quepa uno nuevo de `incoming` caracteres. */
function prune(incoming) {
  const saved = subKeys().map(key => {
    const raw = localStorage.getItem(key) || '';
    let ts = 0;
    try {
      ts = JSON.parse(raw).ts || 0;
    } catch {
      /* roto: se va primero */
    }
    return { key, ts, size: raw.length };
  }).sort((a, b) => b.ts - a.ts);
  let total = incoming;
  saved.forEach(({ key, size }, index) => {
    total += size;
    if (index >= MAX_ENTRIES - 1 || total > MAX_TOTAL) localStorage.removeItem(key);
  });
}
