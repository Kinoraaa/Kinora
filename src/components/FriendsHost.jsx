import { lazy, Suspense, useEffect, useState } from 'react';
import { useAuth } from '../lib/auth';
import { newestUnread, nudgeDue, readClosed, rememberClosed } from '../lib/friendsNudge';
import { FRIENDS_OPEN, resetSocial, useSocial } from '../lib/social';
import { useTvMode } from '../lib/tvMode';

const FriendsPanel = lazy(() => import('./FriendsPanel'));
const STORE = 'kinora:friends-panel';
const PLAYERS = '.stream-player, .embed-player, .evscreen__frame';

const saved = () => {
  try {
    const raw = JSON.parse(sessionStorage.getItem(STORE) || 'null');
    if (raw && (raw.mode === 'open' || raw.mode === 'min')) return raw;
  } catch {
    /* ignore */
  }
  return { mode: 'closed', chat: '' };
};

/**
 * Monta el panel de Amigos solo cuando hace falta (evento `kinora:friends`).
 * Con mensajes sin leer aparece sola, minimizada, para que se vea que existe.
 * El estado (abierto/minimizado y chat activo) sobrevive a la navegación.
 */
export default function FriendsHost() {
  const { user } = useAuth();
  const [panel, setPanel] = useState(saved);
  const [request, setRequest] = useState(0);
  const social = useSocial(user?.id);
  const { active: tvMode } = useTvMode();

  useEffect(() => {
    const open = event => {
      const chat = String(event.detail?.chat || '');
      setPanel(current => ({ mode: 'open', chat: chat || current.chat || '' }));
      setRequest(n => n + 1);
    };
    window.addEventListener(FRIENDS_OPEN, open);
    return () => window.removeEventListener(FRIENDS_OPEN, open);
  }, []);

  useEffect(() => {
    try {
      sessionStorage.setItem(STORE, JSON.stringify(panel));
    } catch {
      /* ignore */
    }
  }, [panel]);

  useEffect(() => {
    if (!user) {
      resetSocial();
      setPanel({ mode: 'closed', chat: '' });
    }
  }, [user]);

  useEffect(() => {
    // En la TV estorbaría al control remoto, y sobre un video taparía los controles.
    if (panel.mode !== 'closed' || !social.ready || tvMode || document.querySelector(PLAYERS)) return;
    const newest = newestUnread(social);
    if (nudgeDue(newest, readClosed())) setPanel({ mode: 'min', chat: newest.key });
  }, [social, panel.mode, tvMode]);

  const changeMode = mode => {
    if (mode === 'closed') rememberClosed(newestUnread(social));
    setPanel(current => ({ ...current, mode }));
  };

  // Minimizada queda fija abajo: con el control, el foco entraba en ella y no volvía a salir.
  if (!user || panel.mode === 'closed' || (tvMode && panel.mode === 'min')) return null;
  return (
    <Suspense fallback={null}>
      <FriendsPanel
        key={user.id}
        mode={panel.mode}
        chat={panel.chat}
        request={request}
        onChat={chat => setPanel(current => ({ ...current, chat }))}
        onMode={changeMode}
      />
    </Suspense>
  );
}
