// Amigos y chat global: llamadas a /api/social/* y un estado compartido.
//
// El panel, el menú de la cuenta, la campana y el botón del perfil leen el
// mismo estado (amigos, solicitudes, no leídos) con `useSocial()`.
import { useEffect, useState } from 'react';

export const FRIENDS_OPEN = 'kinora:friends';
export const GLOBAL_CHAT = 'global';

/** Abre el panel; `detail.chat` = clave del amigo o 'global'. */
export const openFriends = (detail = {}) => window.dispatchEvent(new CustomEvent(FRIENDS_OPEN, { detail }));

/** URL de un GIF servida por Kinora (GIPHY no ve la IP de quien mira). */
const GIF_ID = /^[A-Za-z0-9]{5,40}$/;
export const chatGifUrl = (id, preview = false) =>
  GIF_ID.test(String(id || '')) ? `/api/sgif/${id}${preview ? '_d' : ''}.webp` : '';

const EMPTY = {
  ready: false,
  v: -1,
  me: null,
  friends: [],
  tickets: [],
  feedback_waiting: 0,
  incoming: [],
  outgoing: [],
  global_unread: 0,
  muted_until: 0,
  quick: ['❤️', '😂', '😮', '😢', '😡', '👍', '🔥', '🍿']
};

let snapshot = EMPTY;
let inflight = null;
const listeners = new Set();
const emit = () => listeners.forEach(fn => fn(snapshot));

export class SocialError extends Error {
  constructor(code, data) {
    super(code);
    this.code = code;
    this.data = data || {};
  }
}

async function call(path, body) {
  const init = body === undefined
    ? { credentials: 'same-origin', cache: 'no-store' }
    : {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      };
  const res = await fetch(path, init);
  const data = await res.json().catch(() => null);
  if (!res.ok || !data?.ok) throw new SocialError(data?.error || 'generic', data);
  return data;
}

// Sonido de mensaje nuevo: privados de amigos y respuestas de Kinora (el global sonaría sin parar).
const SOUND_URL = '/assets/sounds/message.mp3?v=2';
let sound = null;
let soundAt = 0;

function playMessageSound() {
  const now = Date.now();
  if (now - soundAt < 1500) return;
  soundAt = now;
  try {
    sound ||= new Audio(SOUND_URL);
    sound.volume = 0.6;
    sound.currentTime = 0;
    // Sin interacción previa el navegador puede bloquearlo: se ignora.
    sound.play()?.catch?.(() => {});
  } catch {
    /* sin audio */
  }
}

function gotNewMessage(prev, next) {
  if (!prev.ready) return false;
  if ((next.feedback_waiting || 0) > (prev.feedback_waiting || 0)) return true;
  const before = [...prev.friends, ...prev.tickets];
  return [...next.friends, ...next.tickets].some(friend => {
    if (!friend.last || friend.last.mine) return false;
    const old = before.find(item => item.key === friend.key);
    if (!old) return friend.unread > 0;
    return (friend.unread || 0) > (old.unread || 0) || friend.last.at > (old.last?.at || 0);
  });
}

export function refreshSocial() {
  inflight ||= call('/api/social/state')
    .then(data => {
      const next = { ...EMPTY, ...data, ready: true };
      if (gotNewMessage(snapshot, next)) playMessageSound();
      snapshot = next;
      emit();
      return snapshot;
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

export const resetSocial = () => {
  snapshot = EMPTY;
  emit();
};

export const socialState = () => snapshot;

/** Estado compartido; con `poll` se refresca cada minuto (para los contadores). */
export function useSocial(userId, { poll = false } = {}) {
  const [state, setState] = useState(snapshot);
  useEffect(() => {
    listeners.add(setState);
    return () => listeners.delete(setState);
  }, []);
  useEffect(() => {
    if (!userId) {
      if (snapshot.ready) resetSocial();
      return undefined;
    }
    refreshSocial().catch(() => {});
    if (!poll) return undefined;
    const timer = window.setInterval(() => {
      if (!document.hidden) refreshSocial().catch(() => {});
    }, 60000);
    return () => window.clearInterval(timer);
  }, [userId, poll]);
  return userId ? state : EMPTY;
}

/** Para el equipo, lo que espera respuesta; para los demás, lo que Kinora les contestó. */
export const feedbackUnread = state =>
  state.me?.admin ? state.feedback_waiting || 0 : state.tickets.reduce((sum, chat) => sum + (chat.unread || 0), 0);

export const unreadTotal = state =>
  state.friends.reduce((sum, chat) => sum + (chat.unread || 0), 0) + feedbackUnread(state) + state.incoming.length;

const after = promise =>
  promise.then(data => {
    refreshSocial().catch(() => {});
    return data;
  });

export const sendFriendRequest = username => after(call('/api/social/request', { username }));
export const respondRequest = (id, accept) => after(call('/api/social/respond', { id, accept }));
export const cancelRequest = id => after(call('/api/social/cancel', { id }));
export const removeFriend = key => after(call('/api/social/remove', { key }));

export const fetchMessages = (chat, before) =>
  call(`/api/social/messages?${new URLSearchParams({ with: chat, ...(before ? { before: String(before) } : {}) })}`);
export const sendMessage = (to, { text = '', gif = '', replyTo = 0 } = {}) =>
  call('/api/social/send', { to, text, gif, reply_to: replyTo || 0 });
export const reactMessage = (id, emoji) => call('/api/social/react', { id, emoji });
export const markRead = (chat, id) => call('/api/social/read', { with: chat, id });
export const deleteMessage = id => call('/api/social/delete', { id });
export const reportMessage = id => call('/api/social/report', { id });
export const muteAuthor = (id, minutes = 60) => call('/api/social/mute', { id, minutes });

/** Long-poll: resuelve cuando hay novedades (o a los ~25 s). */
export function waitSocial(v, wantGlobal, signal) {
  const params = new URLSearchParams({ v: String(v), g: wantGlobal ? '1' : '0' });
  return fetch(`/api/social/wait?${params}`, { credentials: 'same-origin', cache: 'no-store', signal })
    .then(res => res.json().catch(() => null).then(data => ({ status: res.status, data })));
}
