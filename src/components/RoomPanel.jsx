import { useEffect, useRef, useState } from 'react';
import { Check, Link2 } from 'lucide-react';
import ChatPanel from './ChatPanel';
import { keyFragment } from '../lib/e2ee';
import { createShare } from '../lib/chat';
import { pathFor } from '../lib/routes';
import { useT } from '../i18n';
import './RoomPanel.css';

function sessionKey(roomId) {
  return `kinora:room-sid:${roomId || 'x'}`;
}

function getSessionId(roomId) {
  try {
    const k = sessionKey(roomId);
    let sid = localStorage.getItem(k);
    if (!sid) {
      sid = `s_${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`;
      localStorage.setItem(k, sid);
    }
    return sid;
  } catch {
    return `s_${Date.now()}`;
  }
}

async function presence(room, action, sessionId) {
  const body = {
    id: room.room_id,
    s: room.token,
    e: room.exp || room.expires_at || '',
    session_id: sessionId,
    action,
  };
  const res = await fetch('/api/room/presence', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return res.json().catch(() => ({ ok: false }));
}

export default function RoomPanel({ room, onLeave, onBurned }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const [burned, setBurned] = useState(false);
  const sidRef = useRef(getSessionId(room?.room_id));

  useEffect(() => {
    if (!room?.room_id || !room?.token) return undefined;
    let stopped = false;
    let iv = 0;
    const sid = sidRef.current;

    const tick = async (action = 'ping') => {
      try {
        const data = await presence(room, action, sid);
        if (stopped) return;
        if (!data.ok) {
          if (data.burned || data.error === 'burned' || data.error === 'expired') {
            // Sala cerrada o caducada: no hay nada más que avisar. Antes el
            // ping seguía cada 20 s para siempre (410 en bucle en los logs).
            stopped = true;
            window.clearInterval(iv);
            setBurned(true);
            onBurned?.(data);
          }
          return;
        }
        if (data.token) room.token = data.token;
      } catch {
        /* ignore */
      }
    };

    tick('join');
    iv = window.setInterval(() => tick('ping'), 20000);

    const onUnload = () => {
      if (stopped) return;
      try {
        navigator.sendBeacon?.(
          '/api/room/presence',
          new Blob(
            [JSON.stringify({ id: room.room_id, s: room.token, session_id: sid, action: 'leave' })],
            { type: 'application/json' }
          )
        );
      } catch {
        /* ignore */
      }
    };
    window.addEventListener('pagehide', onUnload);

    return () => {
      const alive = !stopped;
      stopped = true;
      window.clearInterval(iv);
      window.removeEventListener('pagehide', onUnload);
      if (alive) presence(room, 'leave', sid);
    };
  }, [room?.room_id, room?.token]);

  const title = room?.watch?.title || t('room.room');

  /* Copiar el enlace de la sala desde aquí, sin el botón grande del chat. */
  const onCopy = async () => {
    try {
      const data = await createShare({
        room: `sala:${room?.room_id || 'x'}`,
        kind: 'title',
        ref: room?.watch?.id || title,
        base: typeof window === 'undefined' ? '' : window.location.pathname,
      });
      const path = data.base || (typeof window === 'undefined' ? '' : window.location.pathname);
      const url = `${window.location.origin}${path}${String(path).includes('?') ? '&' : '?'}chat=${data.code}${keyFragment(room?.room_id)}`;
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2200);
    } catch {
      /* sin portapapeles no se puede hacer más desde aquí */
    }
  };

  /* Botón de salida del chat: si queda alguien la sala sigue y el mando pasa
     a la siguiente persona; vacía, se cierra sola tras la gracia del servidor. */
  const closeRoom = async () => {
    try {
      await presence(room, 'leave', sidRef.current);
    } catch {
      /* aunque falle en el server, el usuario sale de la sala */
    }
    if (onLeave) {
      onLeave();
      return;
    }
    const item = room?.watch;
    const path = item?.id
      ? pathFor({ name: 'watch', item: { id: item.id, media: item.media, title: item.title } }, t)
      : '/';
    window.location.assign(path);
  };

  if (burned) {
    return (
      <aside className="roompanel">
        <header className="roompanel__head">
          <div>
            <p className="roompanel__eyebrow">{t('room.private')}</p>
            <h3>{title}</h3>
          </div>
        </header>
        <div className="roompanel__empty">
          <p>{t('room.burned') || 'La sala estuvo abierta 10 minutos y nadie más entró, así que se cerró sola.'}</p>
        </div>
      </aside>
    );
  }

  return (
    <aside className="roompanel">
      <header className="roompanel__head">
        <div>
          <div className="roompanel__top">
            <p className="roompanel__eyebrow">{t('room.private')}</p>
            <button
              type="button"
              className={`roompanel__copy${copied ? ' is-copied' : ''}`}
              onClick={onCopy}
              title={t('room.copyLink')}
            >
              {copied ? <Check size={11} /> : <Link2 size={11} />}
              {copied ? t('room.copied') : t('room.copyLink')}
            </button>
          </div>
          <h3>{title}</h3>
        </div>
        {onLeave ? (
          <button
            type="button"
            className="btn btn--ghost roompanel__leave"
            onClick={() => {
              presence(room, 'leave', sidRef.current);
              onLeave();
            }}
          >
            {t('room.leave')}
          </button>
        ) : null}
      </header>
      <ChatPanel
        room={`sala:${room?.room_id || 'x'}`}
        kind="title"
        refId={room?.watch?.id || ''}
        title={title}
        base={typeof window === 'undefined' ? '' : window.location.pathname}
        compact
        showShare={false}
        onClose={closeRoom}
      />
    </aside>
  );
}