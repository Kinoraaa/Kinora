import { useCallback, useEffect, useRef, useState } from 'react';
import { Bell, CheckCheck, MessageSquareText, Trophy, UserCheck } from 'lucide-react';
import { useAuth } from '../lib/auth';
import { openProfile } from '../lib/profile';
import { openFriends, respondRequest } from '../lib/social';
import { useT } from '../i18n';
import { useRelativeTime } from '../lib/relativeTime';
import { APP_RELEASE_PUBLISHED, openAppDownloads } from '../lib/appDownloads';
import { CELEBRATE_EVENT, CHECK_EVENT } from '../lib/achievements';
import { ticketChat } from '../lib/feedback';
import { internalPath, navigateInternal, openFeedback } from '../lib/announcements';
import AnnouncementNotice from './AnnouncementNotice';
import DownloadNotice from './DownloadNotice';
import './NotificationBell.css';

const POLL_MS = 45000;
// Invitados: los anuncios leídos se recuerdan solo en este navegador.
const GUEST_READ = 'kinora:guest-notices-read';

const guestRead = () => {
  try {
    const raw = JSON.parse(localStorage.getItem(GUEST_READ) || '[]');
    return new Set(Array.isArray(raw) ? raw : []);
  } catch {
    return new Set();
  }
};

const saveGuestRead = ids => {
  try {
    localStorage.setItem(GUEST_READ, JSON.stringify([...ids].slice(-200)));
  } catch {
    /* ignore */
  }
};

/** Título de los avisos de una conversación de feedback. */
const feedbackLabel = item => ({
  feedback_new: 'notifications.feedbackNew',
  feedback_message: 'notifications.feedbackMessage',
  feedback_reply: 'notifications.feedbackReply',
  feedback_status: item.status === 'declined' ? 'notifications.feedbackDeclined' : 'notifications.feedbackResolved'
})[item.kind];

export default function NotificationBell({ onOpen }) {
  const t = useT();
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState([]);
  const [unread, setUnread] = useState(0);
  const [busyRequest, setBusyRequest] = useState(0);
  const rootRef = useRef(null);
  const markedRef = useRef(new Set());

  const relative = useRelativeTime();

  const load = useCallback(async () => {
    try {
      const response = await fetch('/api/notifications', { cache: 'no-store', credentials: 'same-origin' });
      if (!response.ok) return;
      const data = await response.json();
      if (!data?.ok) return;
      const list = Array.isArray(data.items) ? data.items : [];
      if (data.guest) {
        const seen = guestRead();
        const marked = list.map(item => ({ ...item, read: seen.has(item.id) }));
        setItems(marked);
        setUnread(marked.filter(item => !item.read).length);
        return;
      }
      setItems(list);
      setUnread(Number(data.unread) || 0);
      if (Array.isArray(data.celebrate) && data.celebrate.length) {
        window.dispatchEvent(new CustomEvent(CELEBRATE_EVENT, { detail: data.celebrate }));
      }
    } catch {
      /* sin red: la campana conserva lo último que vio */
    }
  }, [user]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!user) return undefined;
    const timer = window.setInterval(() => {
      if (!document.hidden) load();
    }, POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') load();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener(APP_RELEASE_PUBLISHED, load);
    window.addEventListener(CHECK_EVENT, load);
    return () => {
      window.removeEventListener(CHECK_EVENT, load);
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener(APP_RELEASE_PUBLISHED, load);
    };
  }, [user, load]);

  useEffect(() => {
    if (!open) return undefined;
    load();
    const onPointer = event => {
      if (!rootRef.current?.contains(event.target)) setOpen(false);
    };
    const onKey = event => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', onPointer);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer);
      window.removeEventListener('keydown', onKey);
    };
  }, [open, load]);

  const markAll = () => {
    setUnread(0);
    setItems(current => current.map(item => ({ ...item, read: true })));
    if (!user) {
      const seen = guestRead();
      items.forEach(item => seen.add(item.id));
      saveGuestRead(seen);
      return;
    }
    fetch('/api/notifications/read', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
      credentials: 'same-origin',
    }).catch(() => {});
  };

  const markRead = item => {
    // El clic de un botón también llega a la tarjeta: solo cuenta una vez.
    if (item.read || markedRef.current.has(item.id)) return;
    markedRef.current.add(item.id);
    setItems(current => current.map(entry => (entry.id === item.id ? { ...entry, read: true } : entry)));
    setUnread(current => Math.max(0, current - 1));
    if (!user) {
      const seen = guestRead();
      seen.add(item.id);
      saveGuestRead(seen);
      return;
    }
    fetch('/api/notifications/read', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids: [item.id] }),
      credentials: 'same-origin',
    }).catch(() => {});
  };

  const answer = async (item, accept) => {
    setBusyRequest(item.request);
    markRead(item);
    try {
      const data = await respondRequest(item.request, accept);
      if (accept && data.key) {
        setOpen(false);
        openFriends({ chat: data.key });
      }
    } catch {
      /* ya respondida o cancelada: igual desaparece de la lista */
    } finally {
      setBusyRequest(0);
      setItems(current => current.filter(entry => entry.id !== item.id));
    }
  };

  const openItem = (item, action = '') => {
    setOpen(false);
    markRead(item);
    if (item.kind === 'achievement') {
      openProfile({ me: true, achievements: true });
      return;
    }
    if (item.kind === 'friend_request' || item.kind === 'friend_accept') {
      openFriends();
      return;
    }
    if (item.feedback) {
      openFriends({ chat: ticketChat(item.feedback) });
      return;
    }
    if (item.kind === 'app_release') {
      openAppDownloads();
      return;
    }
    if (item.kind === 'announcement') {
      if (action === 'feedback') openFeedback();
      else if (action === 'link') navigateInternal(item.link);
      return;
    }
    const match = /^(movie|tv):(\d+)(?::(\d+):(\d+))?$/.exec(item.title_key || '');
    if (!match || !onOpen) return;
    const media = match[1];
    onOpen({
      id: Number(match[2]),
      media,
      kind: media,
      season: match[3] ? Number(match[3]) : undefined,
      episode: match[4] ? Number(match[4]) : undefined,
    });
  };

  return (
    <div className="nbell" ref={rootRef}>
      <button
        type="button"
        className="topbar__icon"
        onClick={() => setOpen(value => !value)}
        aria-label={t('notifications.title')}
        aria-haspopup="dialog"
        aria-expanded={open}
        data-tv-back=""
        title={t('notifications.title')}
      >
        <Bell size={18} />
        {unread > 0 ? <span className="topbar__count">{unread > 9 ? '9+' : unread}</span> : null}
      </button>

      {open ? (
        <div className="nbell__panel" role="dialog" aria-label={t('notifications.title')}>
          <header className="nbell__head">
            <strong>{t('notifications.title')}</strong>
            {unread > 0 ? (
              <button type="button" className="nbell__mark" onClick={markAll}>
                <CheckCheck size={13} />
                {t('notifications.markAll')}
              </button>
            ) : null}
          </header>

          {items.length ? (
            <ul className="nbell__list">
              {items.map(item => item.kind === 'app_release' ? (
                <li key={item.id} className="nbell__release" data-unread={item.read ? undefined : ''}>
                  <DownloadNotice
                    platform={item.platform}
                    message={item.snippet}
                    time={relative(item.created_at)}
                    onOpen={() => openItem(item)}
                  />
                </li>
              ) : item.kind === 'announcement' ? (
                // Leerlo (clic en la tarjeta o en «Mostrar más») lo marca como leído sin cerrar la campana.
                <li key={item.id} className="nbell__release" data-unread={item.read ? undefined : ''}
                  onClick={() => markRead(item)}>
                  <AnnouncementNotice
                    kind={item.announcement}
                    title={item.title}
                    message={item.snippet}
                    link={internalPath(item.link)}
                    image={item.image}
                    time={relative(item.created_at)}
                    onFeedback={() => openItem(item, 'feedback')}
                    onLink={() => openItem(item, 'link')}
                  />
                </li>
              ) : item.kind === 'friend_request' ? (
                <li key={item.id} className="nbell__friend" data-unread={item.read ? undefined : ''}>
                  <button
                    type="button"
                    className="nbell__avatar nbell__avatar--btn"
                    onClick={() => {
                      if (!item.username) return;
                      setOpen(false);
                      markRead(item);
                      openProfile({ username: item.username });
                    }}
                    aria-label={item.actor?.name || 'Kinora'}
                  >
                    {item.actor?.avatar ? (
                      <img src={item.actor.avatar} alt="" referrerPolicy="no-referrer" loading="lazy" />
                    ) : (
                      String(item.actor?.name || 'K').slice(0, 1).toUpperCase()
                    )}
                  </button>
                  <span className="nbell__copy">
                    <strong>{t('notifications.friendRequest', { name: item.actor?.name || 'Kinora' })}</strong>
                    <span className="nbell__time">{relative(item.created_at)}</span>
                    <span className="nbell__friend-actions">
                      <button
                        type="button"
                        className="nbell__accept"
                        disabled={busyRequest === item.request}
                        onClick={() => answer(item, true)}
                      >
                        <UserCheck size={13} />
                        {t('notifications.accept')}
                      </button>
                      <button
                        type="button"
                        className="nbell__reject"
                        disabled={busyRequest === item.request}
                        onClick={() => answer(item, false)}
                      >
                        {t('notifications.reject')}
                      </button>
                    </span>
                  </span>
                </li>
              ) : (
                <li key={item.id}>
                  <button
                    type="button"
                    className="nbell__item"
                    data-unread={item.read ? undefined : ''}
                    onClick={() => openItem(item)}
                  >
                    <span className="nbell__avatar" aria-hidden="true">
                      {item.kind === 'achievement' ? (
                        <Trophy size={15} />
                      ) : item.kind === 'feedback_reply' || item.kind === 'feedback_status' ? (
                        <MessageSquareText size={15} />
                      ) : item.actor?.avatar ? (
                        <img src={item.actor.avatar} alt="" referrerPolicy="no-referrer" loading="lazy" />
                      ) : (
                        String(item.actor?.name || 'K').slice(0, 1).toUpperCase()
                      )}
                    </span>
                    <span className="nbell__copy">
                      <strong>{item.kind === 'achievement'
                        ? t('notifications.achievement', { name: t(`profile.badges.${item.achievement}`) })
                        : t(feedbackLabel(item) || (item.kind === 'mention' ? 'notifications.mention'
                          : item.kind === 'friend_accept' ? 'notifications.friendAccept' : 'notifications.reply'), {
                            name: item.actor?.name || 'Kinora'
                          })}</strong>
                      {item.snippet ? <span className="nbell__snippet">{item.snippet}</span> : null}
                      <span className="nbell__time">{relative(item.created_at)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="nbell__empty">{t('notifications.empty')}</p>
          )}
          {!user ? (
            <div className="nbell__guest">
              <p>{t('notifications.guestHint')}</p>
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  window.dispatchEvent(new CustomEvent('kinora:login'));
                }}
              >
                {t('auth.login')}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
