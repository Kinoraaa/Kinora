import { useCallback, useEffect, useSyncExternalStore } from 'react';

// «Mi lista» de la cuenta: la misma en la web, la PC, la TV y el celular. Lo que hay en el navegador es una copia
// para pintar al instante; manda la del servidor.
const PATH = '/api/saved';
const COPY_KEY = 'kinora:lista';
// Hasta diciembre de 2026 la lista vivía solo en cada navegador: se sube una vez a la cuenta y se borra.
const OLD_KEY = 'kinora:mi-lista';
const BATCH = 100;
const PULL_EVERY = 60_000;
const NONE = { userId: '', items: [] };

let state = NONE;
let edits = 0;
let pulledAt = 0;
// Título que se quiso guardar sin sesión: entra en cuanto la cuenta esté lista.
let wanted = null;
// Las peticiones van en fila: dos toques seguidos llegan en el orden en que se dieron.
let queue = Promise.resolve();
const listeners = new Set();

const enqueue = task => {
  queue = queue.then(task, task);
  return queue;
};
const keyOf = item => `${item?.media === 'tv' ? 'tv' : 'movie'}-${item?.id}`;
const slim = ({ id, media, title, name, poster, backdrop, year, rating, kind, genre_ids }) =>
  ({ id, media: media === 'tv' ? 'tv' : 'movie', title: title || name || '', poster, backdrop, year, rating, kind, genre_ids });

const read = key => {
  try {
    return JSON.parse(localStorage.getItem(key) || 'null');
  } catch {
    return null;
  }
};
const write = (key, value) => {
  try {
    if (value) localStorage.setItem(key, JSON.stringify(value));
    else localStorage.removeItem(key);
  } catch {
    /* almacenamiento bloqueado: la lista sigue en la cuenta */
  }
};
const oldItems = () => {
  const old = read(OLD_KEY);
  return Array.isArray(old) ? old.filter(item => item?.id) : [];
};

const publish = next => {
  state = next;
  if (state.userId) write(COPY_KEY, state);
  listeners.forEach(listener => listener());
};

const post = body => fetch(PATH, {
  method: 'POST',
  credentials: 'same-origin',
  // Que se guarde aunque la persona cambie de página justo después.
  keepalive: true,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body)
}).then(response => response.ok, () => false);

async function pull(userId) {
  if (state.userId !== userId) return;
  pulledAt = Date.now();
  const old = oldItems();
  for (let at = old.length; at > 0; at -= BATCH) {
    // De la más vieja a la más nueva, para que quede en el mismo orden.
    if (!await post({ add: old.slice(Math.max(0, at - BATCH), at).map(slim) }) || state.userId !== userId) return;
  }
  write(OLD_KEY, null);
  try {
    const response = await fetch(PATH, { credentials: 'same-origin', cache: 'no-store' });
    const answer = response.ok ? await response.json() : null;
    // Si se guardó algo mientras llegaba, esta lista ya es vieja: se pide otra al terminar.
    if (answer?.ok && state.userId === userId && !edits) publish({ userId, items: answer.items });
  } catch {
    /* sin conexión: queda la copia */
  }
}

export function loadSaved(userId = '') {
  if (state.userId !== userId) {
    edits = 0;
    const copy = read(COPY_KEY);
    const items = copy?.userId === userId && Array.isArray(copy.items) ? copy.items : [];
    const known = new Set(items.map(keyOf));
    publish(userId ? { userId, items: [...oldItems().filter(item => !known.has(keyOf(item))), ...items] } : NONE);
  }
  if (!userId) return Promise.resolve();
  const asked = wanted;
  wanted = null;
  if (asked && !isSaved(asked)) void toggleSaved(asked);
  return enqueue(() => pull(userId));
}

export const savedState = () => state;
export const isSaved = item => state.items.some(entry => keyOf(entry) === keyOf(item));

/** Pone o quita el título al momento. Devuelve si la cuenta lo guardó; si no, la lista vuelve a como estaba. */
export function toggleSaved(item) {
  const { userId } = state;
  if (!userId || !item?.id) return Promise.resolve(false);
  const key = keyOf(item);
  const before = state.items;
  const on = !isSaved(item);
  edits += 1;
  publish({ userId, items: on ? [slim(item), ...before] : before.filter(entry => keyOf(entry) !== key) });
  let saved = false;
  return enqueue(async () => {
    if (state.userId !== userId) return;
    saved = await post(on ? { add: [slim(item)] } : { remove: { media: slim(item).media, id: item.id } });
    if (state.userId !== userId) return;
    edits -= 1;
    if (!saved) {
      const items = state.items.filter(entry => keyOf(entry) !== key);
      const place = before.findIndex(entry => keyOf(entry) === key);
      if (!on) items.splice(place, 0, before[place]);
      publish({ userId, items });
    }
    if (!edits) await pull(userId);
  }).then(() => saved);
}

/** Tras iniciar sesión desde «Mi lista»: guarda el título que se quería. */
export function saveAfterLogin(item) {
  if (!state.userId) wanted = item;
  else if (!isSaved(item)) void toggleSaved(item);
}

const subscribe = listener => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export function useSavedList(userId = '') {
  const current = useSyncExternalStore(subscribe, savedState, () => NONE);
  useEffect(() => {
    void loadSaved(userId || '');
    if (!userId) return undefined;
    // Lo guardado en otro equipo aparece al volver a esta pestaña.
    const back = () => {
      if (document.visibilityState === 'visible' && Date.now() - pulledAt > PULL_EVERY) void loadSaved(userId);
    };
    document.addEventListener('visibilitychange', back);
    return () => document.removeEventListener('visibilitychange', back);
  }, [userId]);
  const items = userId && current.userId === userId ? current.items : NONE.items;
  const has = useCallback(item => Boolean(item) && items.some(entry => keyOf(entry) === keyOf(item)), [items]);
  return { items, has };
}
