import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Bookmark, History, LogIn, LogOut, Radio, Settings, ShieldAlert, ShieldCheck, UserRound, Users, X } from 'lucide-react';
import { openProfile } from '../lib/profile';
import { openFriends, unreadTotal, useSocial } from '../lib/social';
import { fetchEvents } from '../lib/events';
import { preloadGoogleIdentity, useAuth } from '../lib/auth';
import { useT } from '../i18n';
import DiscordMark from './DiscordMark';
import SettingsDialog from './SettingsDialog';
import './AccountButton.css';

const ModerationPanel = lazy(() => import('./ModerationPanel'));

const initialsOf = name =>
  String(name || 'K')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map(part => part.charAt(0))
    .join('')
    .toUpperCase() || 'K';

function Avatar({ user, className = '' }) {
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    setBroken(false);
  }, [user?.avatar]);

  return (
    <span className={`account__avatar-ui${className ? ` ${className}` : ''}`} aria-hidden="true">
      {user?.avatar && !broken ? (
        <img src={user.avatar} alt="" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
      ) : (
        <span className="account__initials">{initialsOf(user?.name)}</span>
      )}
    </span>
  );
}

function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" width="18" height="18" aria-hidden="true" focusable="false">
      <path
        fill="#FFC107"
        d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.3 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"
      />
      <path
        fill="#FF3D00"
        d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"
      />
      <path
        fill="#4CAF50"
        d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z"
      />
      <path
        fill="#1976D2"
        d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.1-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z"
      />
    </svg>
  );
}

export function LoginDialog({ open, onClose, onSuccess, reason }) {
  const t = useT();
  const { busy, signInWithGoogle, signInWithDiscord } = useAuth();
  const [error, setError] = useState('');
  const closeRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    setError('');
    preloadGoogleIdentity();
    const timer = window.setTimeout(() => closeRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      if (event.key === 'Escape' && !busy) onClose();
    };
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = previous;
      window.removeEventListener('keydown', onKey);
    };
  }, [open, busy, onClose]);

  if (!open) return null;

  const messageFor = (caught, provider) => {
    if (caught?.code === 'missing_config') {
      return t('auth.errors.config', { provider: provider === 'google' ? 'Google' : 'Discord' });
    }
    if (caught?.code === 'popup_blocked') return t('auth.errors.popup');
    if (caught?.code === 'cancelled') return t('auth.errors.cancelled');
    return t('auth.errors.generic');
  };

  const start = async provider => {
    setError('');
    try {
      const entered = await (provider === 'google' ? signInWithGoogle() : signInWithDiscord());
      if (entered) onSuccess?.();
      onClose();
    } catch (caught) {
      if (import.meta.env.DEV) console.warn('[auth]', caught);
      setError(messageFor(caught, provider));
    }
  };

  return createPortal(
    <div
      className="auth"
      onMouseDown={event => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <section
        className="auth__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-title"
        aria-describedby="auth-subtitle"
      >
        <button
          ref={closeRef}
          type="button"
          className="auth__close"
          onClick={onClose}
          disabled={Boolean(busy)}
          aria-label={t('common.close')}
        >
          <X size={17} />
        </button>

        <div className="auth__mark" aria-hidden="true">
          <img src="/assets/kinora-logo.svg" alt="" width={24} height={24} />
        </div>

        <h2 id="auth-title" className="auth__title">
          {t('auth.title')}
        </h2>
        <p id="auth-subtitle" className="auth__text">
          {t(reason === 'download' ? 'auth.downloadLogin' : 'auth.subtitle')}
        </p>

        <div className="auth__providers">
          <button
            type="button"
            className="auth__provider auth__provider--google"
            onClick={() => start('google')}
            disabled={Boolean(busy)}
          >
            {busy === 'google' ? <span className="auth__spinner auth__spinner--dark" /> : <GoogleMark />}
            <span>{busy === 'google' ? t('auth.connecting') : t('auth.continueGoogle')}</span>
          </button>

          <button
            type="button"
            className="auth__provider auth__provider--discord"
            onClick={() => start('discord')}
            disabled={Boolean(busy)}
          >
            {busy === 'discord' ? <span className="auth__spinner" /> : <DiscordMark />}
            <span>{busy === 'discord' ? t('auth.connecting') : t('auth.continueDiscord')}</span>
          </button>
        </div>

        {error ? (
          <p className="auth__error" role="alert">
            {error}
          </p>
        ) : null}

        <p className="auth__note">
          <ShieldCheck size={14} />
          {t('auth.privacy')}
        </p>
      </section>
    </div>,
    document.body
  );
}

function LogoutConfirm({ open, onCancel, onConfirm }) {
  const t = useT();
  const cancelRef = useRef(null);
  const [everywhere, setEverywhere] = useState(false);

  useEffect(() => {
    if (!open) return undefined;
    const timer = window.setTimeout(() => cancelRef.current?.focus(), 30);
    const onKey = event => {
      if (event.key === 'Escape') onCancel();
    };
    document.addEventListener('keydown', onKey);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, onCancel]);

  if (!open) return null;

  return createPortal(
    <div
      className="account-confirm"
      onMouseDown={event => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <section
        className="account-confirm__dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="logout-title"
        aria-describedby="logout-text"
      >
        <h2 id="logout-title">{t('auth.logoutConfirmTitle')}</h2>
        <p id="logout-text">{t('auth.logoutConfirmText')}</p>
        <label className="account-confirm__all">
          <input type="checkbox" checked={everywhere} onChange={event => setEverywhere(event.target.checked)} />
          {t('auth.logoutEverywhere')}
        </label>
        <div className="account-confirm__actions">
          <button
            ref={cancelRef}
            type="button"
            className="account-confirm__no"
            onClick={onCancel}
          >
            {t('auth.logoutConfirmNo')}
          </button>
          <button type="button" className="account-confirm__yes" onClick={() => onConfirm(everywhere)}>
            {t('auth.logoutConfirmYes')}
          </button>
        </div>
      </section>
    </div>,
    document.body
  );
}

export default function AccountButton({ onList, onHistory, className = '' }) {
  const t = useT();
  const { user, provider, signOut } = useAuth();
  const [loginOpen, setLoginOpen] = useState(false);
  const [loginReason, setLoginReason] = useState('');
  // Lo que la persona quería hacer (guardar, descargar) sigue solo al entrar.
  const afterLogin = useRef(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [logoutOpen, setLogoutOpen] = useState(false);
  const [modOpen, setModOpen] = useState(null);
  // El botón de Eventos solo aparece si la cuenta tiene permiso de crear.
  const [canEvents, setCanEvents] = useState(false);
  const rootRef = useRef(null);
  const social = useSocial(user?.id, { poll: true });
  const friendsUnread = unreadTotal(social);

  useEffect(() => {
    if (!user) {
      setCanEvents(false);
      return undefined;
    }
    let alive = true;
    fetchEvents()
      .then(data => {
        if (alive) setCanEvents(Boolean(data?.can_create));
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [user?.id]);

  useEffect(() => {
    if (!menuOpen) return undefined;
    const onPointer = event => {
      if (!rootRef.current?.contains(event.target)) setMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointer);
    return () => document.removeEventListener('pointerdown', onPointer);
  }, [menuOpen]);

  useEffect(() => {
    if (!user) setMenuOpen(false);
  }, [user]);

  // Otros bloques (por ejemplo el compositor de comentarios) piden el login
  // con este evento para no duplicar el diálogo en dos sitios.
  useEffect(() => {
    const openLogin = event => {
      setLoginReason(event.detail?.reason || '');
      afterLogin.current = event.detail?.then || null;
      setLoginOpen(true);
    };
    const openSettings = () => {
      setMenuOpen(false);
      setSettingsOpen(true);
    };
    window.addEventListener('kinora:login', openLogin);
    window.addEventListener('kinora:settings', openSettings);
    return () => {
      window.removeEventListener('kinora:login', openLogin);
      window.removeEventListener('kinora:settings', openSettings);
    };
  }, []);

  const providerLabel = provider === 'google' ? 'Google' : provider === 'discord' ? 'Discord' : '';

  const openList = () => {
    setMenuOpen(false);
    onList?.();
  };

  const openHistory = () => {
    setMenuOpen(false);
    onHistory?.();
  };

  const logout = () => {
    setMenuOpen(false);
    setLogoutOpen(true);
  };

  const confirmLogout = everywhere => {
    setLogoutOpen(false);
    signOut({ everywhere });
  };

  return (
    <div className={`account${className ? ` ${className}` : ''}`} ref={rootRef}>
      {user ? (
        <button
          type="button"
          className="account__avatar"
          onClick={() => setMenuOpen(open => !open)}
          aria-label={t('auth.account')}
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          data-tv-back=""
          title={user.name}
        >
          <Avatar user={user} />
          {friendsUnread > 0 ? (
            <span className="account__badge" aria-hidden="true">{friendsUnread > 9 ? '9+' : friendsUnread}</span>
          ) : null}
        </button>
      ) : (
        <button
          type="button"
          className="account__login"
          onClick={() => setLoginOpen(true)}
          aria-label={t('auth.login')}
          title={t('auth.login')}
        >
          <LogIn size={16} strokeWidth={2.3} />
          <span className="account__login-label">{t('auth.login')}</span>
        </button>
      )}

      {menuOpen && user ? (
        <div className="account__menu" role="menu" aria-label={t('auth.account')}>
          <div className="account__identity">
            <Avatar user={user} className="account__avatar-ui--menu" />
            <div className="account__identity-copy">
              <strong>{user.name}</strong>
              {user.email ? <span>{user.email}</span> : null}
              <em>{t('auth.connectedWith', { provider: providerLabel })}</em>
            </div>
          </div>

          <div className="account__menu-actions">
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                openProfile({ me: true });
              }}
            >
              <UserRound size={15} />
              {t('profile.mine')}
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                openFriends();
              }}
            >
              <Users size={15} />
              {t('friends.title')}
              {friendsUnread > 0 ? <span className="account__menu-count">{friendsUnread > 99 ? '99+' : friendsUnread}</span> : null}
            </button>
            <button type="button" role="menuitem" onClick={openList}>
              <Bookmark size={15} />
              {t('auth.viewList')}
            </button>
            <button type="button" role="menuitem" onClick={openHistory}>
              <History size={15} />
              {t('auth.history')}
            </button>
            {canEvents ? (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setMenuOpen(false);
                  // Recarga a la sección: tiene su propia ruta e historial.
                  window.location.assign('/eventos');
                }}
              >
                <Radio size={15} />
                Eventos
              </button>
            ) : null}
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                setSettingsOpen(true);
              }}
            >
              <Settings size={15} />
              {t('auth.settings')}
            </button>
            {user.admin ? (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setMenuOpen(false);
                  setModOpen(true);
                }}
              >
                <ShieldAlert size={15} />
                {t('mod.menu')}
                {social.feedback_waiting ? (
                  <span className="account__menu-count">{social.feedback_waiting > 99 ? '99+' : social.feedback_waiting}</span>
                ) : null}
              </button>
            ) : null}
            <button type="button" role="menuitem" className="account__logout" onClick={logout}>
              <LogOut size={15} />
              {t('auth.logout')}
            </button>
          </div>
        </div>
      ) : null}

      <LoginDialog open={loginOpen} reason={loginReason} onSuccess={() => afterLogin.current?.()} onClose={() => {
        afterLogin.current = null;
        setLoginOpen(false);
        setLoginReason('');
      }} />
      <SettingsDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} />
      {user?.admin && modOpen !== null ? (
        <Suspense fallback={null}>
          <ModerationPanel open={modOpen} onClose={() => setModOpen(false)} />
        </Suspense>
      ) : null}
      <LogoutConfirm
        open={logoutOpen}
        onCancel={() => setLogoutOpen(false)}
        onConfirm={confirmLogout}
      />
    </div>
  );
}
