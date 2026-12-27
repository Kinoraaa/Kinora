// Conversaciones de feedback dentro del panel de Amigos: filas, cabecera, mensaje original y estado.
import { useState } from 'react';
import { ArrowUpRight, Zap } from 'lucide-react';
import { useT } from '../i18n';
import { labelForLang } from '../lib/audioLangs';
import { FEEDBACK_STATUSES } from '../lib/feedback';
import { useRelativeTime } from '../lib/relativeTime';
import './TicketChat.css';

const VISIBLE = 3;

export function KinoraAvatar({ size = 34 }) {
  return (
    <span className="fp-avatar tk-avatar" style={{ width: size, height: size }} aria-hidden="true">
      <img src="/assets/kinora-logo.png" alt="" />
    </span>
  );
}

export function StatusChip({ status }) {
  const t = useT();
  return <span className={`tk-chip is-${status}`}>{t(`feedback.statuses.${status}`)}</span>;
}

/** «Mis mensajes a Kinora»: una fila por envío, con lo último que se dijo. */
export function TicketRows({ tickets, chat, onPick }) {
  const t = useT();
  const [all, setAll] = useState(false);
  if (!tickets.length) return null;
  // El chat abierto y los no leídos se ven siempre, aunque la lista esté recogida.
  const shown = all ? tickets : tickets.filter((item, index) => index < VISIBLE || item.unread || item.key === chat);
  return (
    <section className="fp-section">
      <h4>{t('feedback.mine')}</h4>
      {shown.map(item => (
        <button key={item.key} type="button" className={`fp-row${chat === item.key ? ' is-active' : ''}`}
          onClick={() => onPick(item.key)}>
          <KinoraAvatar />
          <span className="fp-row__copy">
            <strong className="tk-row__name" dir="auto">{item.title || t(`feedback.categories.${item.category}`)}</strong>
            <span className="tk-row__line">
              <StatusChip status={item.status} />
              <em dir="auto">{item.last ? item.last.text || (item.last.gif ? t('friends.gif') : '') : item.message}</em>
            </span>
          </span>
          {item.unread ? <em className="fp-count">{item.unread > 99 ? '99+' : item.unread}</em> : null}
        </button>
      ))}
      {shown.length < tickets.length ? (
        <button type="button" className="tk-more" onClick={() => setAll(true)}>
          {t('feedback.showAll', { count: tickets.length })}
        </button>
      ) : null}
    </section>
  );
}

/** Moderación cambia el estado aquí mismo; quien envió solo lo ve. */
export function TicketStatus({ status, busy, onChange }) {
  const t = useT();
  return (
    <div className="tk-status" role="group" aria-label={t('feedback.status')}>
      {FEEDBACK_STATUSES.map(value => (
        <button key={value} type="button" className={`tk-chip is-${value}`} aria-pressed={status === value}
          disabled={busy} onClick={() => status !== value && onChange(value)}>
          {t(`feedback.statuses.${value}`)}
        </button>
      ))}
    </div>
  );
}

/** El mensaje que abrió la conversación. */
export function TicketCard({ ticket }) {
  const t = useT();
  const relative = useRelativeTime();
  return (
    <li className="tk-card">
      <div className="tk-card__meta">
        <strong>{t(`feedback.categories.${ticket.category}`)}</strong>
        <time>{relative(ticket.created_at)}</time>
      </div>
      {ticket.title ? (
        <p className="tk-card__title">
          {ticket.tmdb_id ? (
            <a href={`https://www.themoviedb.org/${ticket.media === 'tv' ? 'tv' : 'movie'}/${ticket.tmdb_id}`}
              target="_blank" rel="noreferrer"><span dir="auto">{ticket.title}</span><ArrowUpRight size={13} aria-hidden="true" /></a>
          ) : <span dir="auto">{ticket.title}</span>}
          <small>{[ticket.media && t(`feedback.media.${ticket.media}`), ticket.year, labelForLang(ticket.audio, t)]
            .filter(Boolean).join(' · ')}</small>
        </p>
      ) : null}
      {ticket.message ? <p className="tk-card__text" dir="auto">{ticket.message}</p> : null}
    </li>
  );
}

const QUICK = ['askDetails', 'checking', 'fixed', 'added', 'unavailable', 'thanks'];

/** Textos listos para moderación: se copian al cuadro y se pueden editar antes de enviar. */
export function QuickReplies({ open, onToggle, onPick }) {
  const t = useT();
  return (
    <>
      <button type="button" onClick={onToggle} aria-expanded={open}
        aria-label={t('feedback.quick')} title={t('feedback.quick')}>
        <Zap size={16} />
      </button>
      {open ? (
        <div className="tk-quick" role="group" aria-label={t('feedback.quick')}>
          {QUICK.map(key => {
            const text = t(`feedback.quickReplies.${key}`);
            return <button key={key} type="button" onClick={() => onPick(text)}>{text}</button>;
          })}
        </div>
      ) : null}
    </>
  );
}
