import { lazy, Suspense, useEffect, useState } from 'react';
import { useAuth } from '../lib/auth';
import { FRIENDS_OPEN, resetSocial } from '../lib/social';

const FriendsPanel = lazy(() => import('./FriendsPanel'));
const STORE = 'kinora:friends-panel';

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
 * El estado (abierto/minimizado y chat activo) sobrevive a la navegación.
 */
export default function FriendsHost() {
  const { user } = useAuth();
  const [panel, setPanel] = useState(saved);
  const [request, setRequest] = useState(0);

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

  if (!user || panel.mode === 'closed') return null;
  return (
    <Suspense fallback={null}>
      <FriendsPanel
        key={user.id}
        mode={panel.mode}
        chat={panel.chat}
        request={request}
        onChat={chat => setPanel(current => ({ ...current, chat }))}
        onMode={mode => setPanel(current => ({ ...current, mode }))}
      />
    </Suspense>
  );
}
