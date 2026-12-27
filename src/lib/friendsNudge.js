// Barra minimizada de Amigos que aparece sola cuando hay algo sin leer.
const CLOSED_KEY = 'kinora:friends-nudge-closed';
const REST_MS = 12 * 60 * 60 * 1000;

/** Lo más reciente sin leer: { key, at } (key '' = una solicitud de amistad), o null. */
export function newestUnread(state) {
  const pending = [
    ...[...state.friends, ...state.tickets].filter(chat => chat.unread && chat.last).map(chat => ({ key: chat.key, at: chat.last.at })),
    ...state.incoming.map(item => ({ key: '', at: item.at }))
  ];
  return pending.reduce((top, item) => (!top || item.at > top.at ? item : top), null);
}

/** Quien la cierra no la vuelve a ver por lo mismo hasta 12 horas después; algo nuevo sí la muestra. */
export const nudgeDue = (newest, closed, now = Date.now()) =>
  Boolean(newest) && (!closed || newest.at > closed.at || now - closed.when > REST_MS);

export function readClosed() {
  try {
    const raw = JSON.parse(localStorage.getItem(CLOSED_KEY) || 'null');
    return raw && Number.isFinite(raw.at) && Number.isFinite(raw.when) ? raw : null;
  } catch {
    return null;
  }
}

export function rememberClosed(newest, now = Date.now()) {
  try {
    localStorage.setItem(CLOSED_KEY, JSON.stringify({ at: newest?.at || 0, when: now }));
  } catch {
    /* sin almacenamiento: reaparece en la próxima visita */
  }
}
