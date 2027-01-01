/** Copia del historial en la cuenta: el mismo «Seguir viendo» en el celular, la PC y la TV. */
import { useEffect, useRef } from 'react';
import { clearHistory, clearedAt, historyEntryKey, mergeHistory, saveProgress, setClockOffset } from './history.js';

const PATH = '/api/progress';
// Mientras se ve algo se avisa una vez por minuto; al salir o esconder la página, al momento.
const SEND_EVERY = 60_000;
const PULL_EVERY = 5 * 60_000;
const BATCH = 40;

const pending = new Map();
let account = '';
let timer = 0;
let pulledAt = 0;
// La página se está escondiendo o cerrando: lo que se guarde ahora no puede esperar.
let leaving = false;

const send = body => fetch(PATH, {
  method: 'POST',
  credentials: 'same-origin',
  // Que llegue aunque la persona cierre la pestaña justo después.
  keepalive: true,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body)
});

function schedule() {
  if (!timer && pending.size) timer = window.setTimeout(flushHistory, SEND_EVERY);
}

const queue = entry => {
  const key = historyEntryKey(entry);
  // Lo que falló no pisa lo que se vio mientras tanto.
  if (!(pending.get(key)?.updatedAt > entry.updatedAt)) pending.set(key, entry);
};

/** Manda a la cuenta lo que falte por guardar. */
export async function flushHistory() {
  window.clearTimeout(timer);
  timer = 0;
  if (!account || !pending.size) return;
  const from = account;
  const items = [...pending.values()].slice(0, BATCH);
  items.forEach(entry => pending.delete(historyEntryKey(entry)));
  let retry = false;
  try {
    const response = await send({ items });
    retry = response.status === 429 || response.status >= 500;
  } catch {
    retry = true;
  }
  if (account !== from) return;
  if (retry) items.forEach(queue);
  else if (pending.size) return void flushHistory();
  schedule();
}

/** Trae el historial de la cuenta. Devuelve si cambió el de este equipo. */
async function pullHistory(userId) {
  pulledAt = Date.now();
  try {
    const response = await fetch(PATH, { credentials: 'same-origin', cache: 'no-store' });
    if (!response.ok) return false;
    const data = await response.json();
    if (account !== userId) return false;
    setClockOffset(data.now - Date.now());
    // Un borrado hecho sin conexión: se termina ahora.
    const cleared = clearedAt(userId);
    if (cleared > data.cleared_at) await send({ clear: cleared });
    if (account !== userId) return false;
    const { changed, missing } = mergeHistory(userId, data.items, Math.max(cleared, data.cleared_at));
    missing.forEach(queue);
    void flushHistory();
    return changed;
  } catch {
    return false;
  }
}

/** Guarda el minuto aquí y lo deja listo para la cuenta. */
export function recordProgress(userId, payload) {
  const entry = saveProgress(userId, payload);
  if (!entry || account !== userId) return;
  pending.set(historyEntryKey(entry), entry);
  if (leaving) void flushHistory();
  else schedule();
}

export function forgetHistory(userId) {
  const at = clearHistory(userId);
  pending.clear();
  if (at) void send({ clear: at }).catch(() => {});
}

export function useHistorySync(userId, onChange) {
  const changed = useRef(onChange);
  changed.current = onChange;
  useEffect(() => {
    account = userId || '';
    pending.clear();
    if (!userId) return undefined;
    const pull = () => pullHistory(userId).then(news => { if (news && account === userId) changed.current(); });
    // El reproductor guarda su último minuto en este mismo aviso, después de esta función.
    const onLeave = () => {
      leaving = true;
      window.setTimeout(() => { leaving = false; }, 0);
      void flushHistory();
    };
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') onLeave();
      else if (Date.now() - pulledAt > PULL_EVERY) void pull();
    };
    void pull();
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onLeave);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onLeave);
    };
  }, [userId]);
}
