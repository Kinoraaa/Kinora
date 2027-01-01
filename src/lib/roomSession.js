// Sesión de esta persona en cada sala privada. Quien la crea guarda la que le dio el servidor:
// con ella se sabe que la sala es suya al volver, aunque recargue o entre otra gente antes.

const keyFor = roomId => `kinora:room-sid:${roomId || 'x'}`;

export function rememberRoomSession(roomId, sessionId) {
  try {
    if (roomId && sessionId) localStorage.setItem(keyFor(roomId), sessionId);
  } catch {
    /* sin almacenamiento entra como una persona más */
  }
}

export function roomSession(roomId) {
  const fresh = `s_${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`;
  try {
    const saved = localStorage.getItem(keyFor(roomId));
    if (saved) return saved;
    localStorage.setItem(keyFor(roomId), fresh);
  } catch {
    /* dura lo que dure la página */
  }
  return fresh;
}
