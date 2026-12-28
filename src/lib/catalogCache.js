// Catálogo guardado en el navegador: portada, listados, fichas y géneros. Son iguales
// para todo el mundo y cambian poco; pedirlos en cada visita solo hacía esperar.
// Si cambia la forma de alguna respuesta, sube el número de STORE.
const STORE = 'kinora-catalogo-1';
const SCOPE_KEY = 'kinora:catalogo-seguro';
const MAX_KEPT = 160;
const MAX_MEMORY = 60;
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
/** Con el servidor caído, una copia de hasta esta edad es mejor que un error. */
const RESCUE = 7 * DAY;

// [vale tal cual, se enseña mientras se renueva por detrás]
const LIFE = {
  '/api/genres': [7 * DAY, 30 * DAY],
  '/api/home': [30 * MINUTE, 12 * HOUR],
  '/api/browse': [30 * MINUTE, 6 * HOUR],
  '/api/title_shelves': [3 * HOUR, DAY],
  '/api/related': [12 * HOUR, 7 * DAY],
  // Sin segunda edad: una temporada o un episodio nuevos deben salir al entrar.
  '/api/detail': [3 * HOUR, 0],
  '/api/season': [HOUR, 0]
};
// El servidor recorta estas en modo seguro: se guardan aparte, nunca mezcladas.
const FILTERED = new Set(['/api/home', '/api/browse', '/api/title_shelves', '/api/related']);

const memory = new Map();
const renewing = new Set();

const readScope = () => {
  try {
    return localStorage.getItem(SCOPE_KEY) === '1';
  } catch {
    return false;
  }
};
let safeScope = readScope();

/** Modo seguro de la cuenta. Se recuerda para acertar antes de que lleguen los ajustes. */
export function setCatalogSafe(safe) {
  safeScope = Boolean(safe);
  try {
    if (safeScope) localStorage.setItem(SCOPE_KEY, '1');
    else localStorage.removeItem(SCOPE_KEY);
  } catch {
    /* almacenamiento bloqueado */
  }
}

export const isCatalogPath = path => path in LIFE;

const keyFor = (path, url, safe) => `/_catalogo/${FILTERED.has(path) && safe ? 'seguro' : 'todo'}${url}`;

/** Filas compartidas por todas las fichas, sin el título que se está viendo. */
export const shelvesWithout = (shelves, id) => shelves.map(row => ({
  ...row,
  items: row.items.filter(item => String(item.id) !== String(id)).slice(0, row.key === 'top10' ? 10 : 20)
})).filter(row => row.items.length);

/** Una lista vacía o el aviso a los plugins no se guardan: suelen ser un fallo pasajero. */
export function worthKeeping(data) {
  if (!data || typeof data !== 'object' || data.error || data.notice) return false;
  if (data.id) return true;
  return Object.values(data).some(value => Array.isArray(value) && value.length > 0);
}

async function read(key) {
  const known = memory.get(key);
  if (known) return known;
  try {
    const kept = await (await caches.open(STORE)).match(key);
    if (!kept) return null;
    const entry = { at: Number(kept.headers.get('x-kept-at')) || 0, data: await kept.json() };
    remember(key, entry);
    return entry;
  } catch {
    return null; // navegadores de TV viejos o almacenamiento bloqueado
  }
}

function remember(key, entry) {
  memory.delete(key);
  memory.set(key, entry);
  if (memory.size > MAX_MEMORY) memory.delete(memory.keys().next().value);
}

async function keep(key, data) {
  const at = Date.now();
  remember(key, { at, data });
  try {
    const store = await caches.open(STORE);
    await store.put(key, new Response(JSON.stringify(data), {
      headers: { 'content-type': 'application/json', 'x-kept-at': String(at) }
    }));
    const keys = await store.keys();
    await Promise.all(keys.slice(0, Math.max(0, keys.length - MAX_KEPT)).map(old => store.delete(old)));
  } catch {
    /* sin espacio o sin permiso: queda en memoria esta visita */
  }
}

/**
 * Respuesta de `path`, guardada si aún sirve. `load(signal)` la pide de verdad y
 * devuelve `{ data, safe }`; `safe` lo dice el servidor y decide en qué cajón queda.
 */
export async function cachedCatalog(path, url, signal, load) {
  const [fresh, stale] = LIFE[path];
  const key = keyFor(path, url, safeScope);
  const fetchIt = async asked => {
    const { data, safe } = await load(asked);
    if (worthKeeping(data)) void keep(keyFor(path, url, safe), data);
    return data;
  };
  const entry = await read(key);
  if (signal?.aborted) throw signal.reason;
  const age = entry ? Date.now() - entry.at : Infinity;
  if (age >= 0 && age < fresh) return entry.data;
  if (age >= 0 && age < stale) {
    if (!renewing.has(key)) {
      renewing.add(key);
      fetchIt().catch(() => {}).finally(() => renewing.delete(key));
    }
    return entry.data;
  }
  try {
    return await fetchIt(signal);
  } catch (error) {
    const down = !error?.status || error.status >= 500;
    if (entry && down && !signal?.aborted && age < RESCUE) return entry.data;
    throw error;
  }
}
