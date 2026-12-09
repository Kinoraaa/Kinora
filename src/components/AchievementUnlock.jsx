import { useEffect, useRef, useState } from 'react';
import { Trophy, X } from 'lucide-react';
import { useT } from '../i18n';
import { useAuth } from '../lib/auth';
import { CELEBRATE_EVENT, markAchievementsSeen, metalStyle } from '../lib/achievements';
import { loadBadgeFont, openProfile } from '../lib/profile';
import { MedalImage } from './AchievementMedals';
import './Achievements.css';

const HOLD_MS = 5600;
const HOLD_QUEUED_MS = 3000;
const EXIT_MS = 520;
const FIRST_DELAY_MS = 1400;
const SPARKS = 10;

/** Pantalla completa o pestaña oculta: la alerta espera para no tapar el video. */
function useBusyScreen() {
  const read = () => Boolean(document.fullscreenElement || document.webkitFullscreenElement || document.hidden);
  const [busy, setBusy] = useState(read);
  useEffect(() => {
    const update = () => setBusy(read());
    document.addEventListener('fullscreenchange', update);
    document.addEventListener('webkitfullscreenchange', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      document.removeEventListener('fullscreenchange', update);
      document.removeEventListener('webkitfullscreenchange', update);
      document.removeEventListener('visibilitychange', update);
    };
  }, []);
  return busy;
}

/**
 * Alerta de «logro desbloqueado» al estilo de los videojuegos. Reutiliza la
 * placa metálica del logro. Se muestra una vez por logro (el servidor guarda
 * cuáles ya se celebraron), también para los logros conseguidos antes.
 */
export default function AchievementUnlock() {
  const t = useT();
  const { user } = useAuth();
  const busy = useBusyScreen();
  const [queue, setQueue] = useState([]);
  const [current, setCurrent] = useState(null);
  const [leaving, setLeaving] = useState(false);
  const [ready, setReady] = useState(false);
  const known = useRef(new Set());

  useEffect(() => {
    known.current = new Set();
    setQueue([]);
    setCurrent(null);
    setReady(false);
    if (!user) return undefined;
    const timer = window.setTimeout(() => setReady(true), FIRST_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [user?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onCelebrate = event => {
      const fresh = (Array.isArray(event.detail) ? event.detail : []).filter(
        badge => badge && typeof badge.id === 'string' && !known.current.has(badge.id)
      );
      if (!fresh.length) return;
      fresh.forEach(badge => known.current.add(badge.id));
      loadBadgeFont();
      setQueue(items => [...items, ...fresh]);
    };
    window.addEventListener(CELEBRATE_EVENT, onCelebrate);
    return () => window.removeEventListener(CELEBRATE_EVENT, onCelebrate);
  }, []);

  useEffect(() => {
    if (current || !queue.length || !ready || busy) return;
    const [next, ...rest] = queue;
    setQueue(rest);
    setLeaving(false);
    setCurrent(next);
    markAchievementsSeen([next.id]);
  }, [current, queue, ready, busy]);

  useEffect(() => {
    if (!current) return undefined;
    const hold = queue.length ? HOLD_QUEUED_MS : HOLD_MS;
    const leave = window.setTimeout(() => setLeaving(true), hold);
    const done = window.setTimeout(() => setCurrent(null), hold + EXIT_MS);
    return () => {
      window.clearTimeout(leave);
      window.clearTimeout(done);
    };
  }, [current]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!current) return null;

  const dismiss = () => {
    setLeaving(true);
    window.setTimeout(() => setCurrent(null), EXIT_MS);
  };
  const name = t(`profile.badges.${current.id}`);

  return (
    <div className="ach-toast-layer" role="status" aria-live="polite">
      <div
        key={current.id}
        className={`ach-toast ach-metal--${current.id}${leaving ? ' is-leaving' : ''}`}
        style={metalStyle(current.id)}
      >
        <span className="ach-toast__eyebrow">
          <Trophy size={13} aria-hidden="true" />
          {t('profile.unlocked')}
        </span>
        <button
          type="button"
          className="ach-plate"
          onClick={() => {
            dismiss();
            openProfile({ me: true, achievements: true });
          }}
        >
          <span className="ach-plate__medal">
            <span className="ach-plate__burst" aria-hidden="true">
              {Array.from({ length: SPARKS }, (_, i) => (
                <i key={i} style={{ '--i': i }} />
              ))}
            </span>
            <MedalImage id={current.id} size={64} />
          </span>
          <span className="ach-plate__text">
            <strong>{name}</strong>
            <span>{t(`profile.badges.${current.id}Hint`)}</span>
          </span>
          {current.rank ? (
            <span className="ach-plate__rank" title={t('profile.rank', { n: current.rank })}>
              <small>#</small>
              {current.rank}
            </span>
          ) : null}
          <span className="ach-plate__shine" aria-hidden="true" />
        </button>
        <button type="button" className="ach-toast__close" onClick={dismiss} aria-label={t('common.close')}>
          <X size={14} />
        </button>
      </div>
    </div>
  );
}
