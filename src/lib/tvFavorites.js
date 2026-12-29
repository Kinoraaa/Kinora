import { useCallback, useEffect, useSyncExternalStore } from 'react';

// Canales favoritos de la cuenta. El servidor los guarda y los devuelve completos,
// aunque sean de un idioma cuya lista no está cargada.
const NONE = { userId: '', channels: [], ready: false, failed: false };
let state = NONE;
let edits = 0;
// Canal marcado sin sesión: se guarda en cuanto la cuenta esté lista.
let wanted = null;
// Las peticiones van en fila: dos toques seguidos llegan en el orden en que se dieron.
let queue = Promise.resolve();
const listeners = new Set();

const publish = next => {
  state = next;
  listeners.forEach(listener => listener());
};
const enqueue = task => {
  queue = queue.then(task, task);
  return queue;
};

export const favoriteState = () => state;

/** Lista con el canal puesto o quitado, sin repetirlo. */
export function withFavorite(channels, channel, on) {
  if (!on) return channels.filter(entry => entry.id !== channel.id);
  return channels.some(entry => entry.id === channel.id) ? channels : [...channels, channel];
}

export function loadFavorites(userId) {
  if (state.userId !== userId) {
    edits = 0;
    publish({ ...NONE, userId });
  }
  if (!userId) return Promise.resolve();
  const asked = wanted;
  wanted = null;
  if (asked) void setFavorite(asked, true);
  return enqueue(async () => {
    if (state.userId !== userId || state.ready) return;
    try {
      const response = await fetch('/api/tv/favorites', { credentials: 'same-origin', cache: 'no-store' });
      const answer = response.ok ? await response.json() : null;
      // Si se tocó un corazón mientras llegaba, esta lista ya es vieja: se pide otra al terminar.
      if (!answer || state.userId !== userId || edits) return;
      publish({ ...state, channels: answer.channels ?? [], ready: true });
    } catch {
      /* sin conexión: se vuelve a pedir la próxima vez */
    }
  });
}

/** Cambia el corazón al momento; si el servidor no lo guarda, vuelve a la lista real. */
export function setFavorite(channel, on) {
  const { userId } = state;
  if (!userId || !channel) return Promise.resolve();
  edits += 1;
  publish({ ...state, channels: withFavorite(state.channels, channel, on), failed: false });
  return enqueue(async () => {
    if (state.userId !== userId) return;
    let saved = false;
    try {
      const response = await fetch('/api/tv/favorites', {
        method: 'POST',
        credentials: 'same-origin',
        // Que se guarde aunque la persona cambie de página justo después.
        keepalive: true,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ channel: channel.id, on })
      });
      saved = response.ok;
    } catch {
      /* sin conexión */
    }
    if (state.userId !== userId) return;
    edits -= 1;
    if (!saved) {
      publish({ ...state, channels: withFavorite(state.channels, channel, !on), ready: false, failed: true });
    }
    if (!edits && !state.ready) void loadFavorites(userId);
  });
}

/** Tras iniciar sesión desde el corazón: guarda el canal que se quería marcar. */
export function favoriteAfterLogin(channel) {
  if (state.userId) return setFavorite(channel, true);
  wanted = channel;
  return Promise.resolve();
}

const subscribe = listener => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export function useTvFavorites(userId = '') {
  const current = useSyncExternalStore(subscribe, favoriteState, () => NONE);
  useEffect(() => {
    void loadFavorites(userId || '');
  }, [userId]);
  const mine = userId && current.userId === userId ? current : NONE;
  const has = useCallback(id => mine.channels.some(channel => channel.id === id), [mine.channels]);
  return { channels: mine.channels, failed: mine.failed, has };
}
