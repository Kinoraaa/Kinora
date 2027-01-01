// Conversaciones de feedback dentro del panel de Amigos: filas, cabecera, mensaje original y estado.
import { useEffect, useState } from 'react';
import { ArrowUpRight, Check, Loader2, MessageSquarePlus, Zap } from 'lucide-react';
import { useT } from '../i18n';
import { labelForLang } from '../lib/audioLangs';
import { openFeedback } from '../lib/announcements';
import { FEEDBACK_CATEGORIES, FEEDBACK_CHANGED, FEEDBACK_STATUSES, MOD_FEEDBACK_PATH, feedbackRequest } from '../lib/feedback';
import { useRelativeTime } from '../lib/relativeTime';
import { Avatar, PersonName } from './ChatPerson';
import FilterSelect from './FilterSelect';
import './TicketChat.css';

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

function Row({ item, active, title, avatar, mark, time, onPick }) {
  const t = useT();
  return (
    <button type="button" className={`fp-row${active ? ' is-active' : ''}`} onClick={() => onPick(item.key)}>
      {avatar}
      <span className="fp-row__copy">
        <span className="tk-row__top">
          {title}
          <time className="fp-row__time">{time}</time>
        </span>
        <span className="tk-row__line">
          <StatusChip status={item.status} />
          <em dir="auto">
            {item.last
              ? `${item.last.mine ? `${t('friends.you')}: ` : ''}${item.last.text || (item.last.gif ? t('friends.gif') : '')}`
              : item.message || item.title}
          </em>
        </span>
      </span>
      {mark}
    </button>
  );
}

/** Columna de Feedback: el equipo ve todas las conversaciones; los demás, las suyas. */
export function FeedbackSide({ state, chat, tick, onPick }) {
  return state.me?.admin
    ? <Inbox chat={chat} tick={tick} onPick={onPick} />
    : <OwnTickets tickets={state.tickets} chat={chat} onPick={onPick} />;
}

/** «Mis mensajes a Kinora»: una fila por envío, con lo último que se dijo. */
function OwnTickets({ tickets, chat, onPick }) {
  const t = useT();
  const relative = useRelativeTime();
  return (
    <>
      <button type="button" className="fp-side__add" onClick={openFeedback}>
        <MessageSquarePlus size={15} aria-hidden="true" />
        {t('notifications.giveFeedback')}
      </button>
      <div className="fp-side__scroll">
        {tickets.length ? (
          <section className="fp-section">
            <h4>{t('feedback.mine')}</h4>
            {tickets.map(item => (
              <Row key={item.key} item={item} active={chat === item.key} onPick={onPick} avatar={<KinoraAvatar />}
                title={<strong className="tk-row__name" dir="auto">{item.title || t(`feedback.categories.${item.category}`)}</strong>}
                time={relative(item.last?.at || item.created_at)}
                mark={item.unread ? <em className="fp-count">{item.unread > 99 ? '99+' : item.unread}</em> : null} />
            ))}
          </section>
        ) : <p className="fp-empty">{t('feedback.lead')}</p>}
      </div>
    </>
  );
}

const STEP = 30;

/** Bandeja del equipo. Nada desaparece al resolverlo: los filtros solo ayudan a buscar. */
function Inbox({ chat, tick, onPick }) {
  const t = useT();
  const relative = useRelativeTime();
  const [status, setStatus] = useState('');
  const [category, setCategory] = useState('');
  const [limit, setLimit] = useState(STEP);
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [changed, setChanged] = useState(0);

  useEffect(() => {
    const reload = () => setChanged(value => value + 1);
    window.addEventListener(FEEDBACK_CHANGED, reload);
    return () => window.removeEventListener(FEEDBACK_CHANGED, reload);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    feedbackRequest(`${MOD_FEEDBACK_PATH}?${new URLSearchParams({ status, category, limit })}`, { signal: controller.signal })
      .then(result => {
        setData(result);
        setFailed(false);
      })
      .catch(() => !controller.signal.aborted && setFailed(true));
    return () => controller.abort();
  }, [status, category, limit, tick, changed]);

  const filter = set => value => {
    set(value);
    setLimit(STEP);
    setData(null);
  };

  return (
    <>
      <div className="tk-filters">
        <FilterSelect portal label={t('feedback.status')} value={status} anyLabel={t('feedback.allStatuses')}
          options={['waiting', ...FEEDBACK_STATUSES].map(value => ({
            value, label: t(value === 'waiting' ? 'feedback.waiting' : `feedback.statuses.${value}`)
          }))}
          onChange={filter(setStatus)} />
        <FilterSelect portal label={t('feedback.category')} value={category} anyLabel={t('feedback.allCategories')}
          options={FEEDBACK_CATEGORIES.map(value => ({ value, label: t(`feedback.categories.${value}`) }))}
          onChange={filter(setCategory)} />
      </div>
      <div className="fp-side__scroll" aria-busy={!data && !failed}>
        {data?.items.map(item => (
          <Row key={item.key} item={item} active={chat === item.key} onPick={onPick}
            avatar={<Avatar person={item.author} />} title={<PersonName person={item.author} />}
            time={relative(item.last?.at || item.created_at)}
            mark={item.waiting ? <i className="tk-waiting" role="img" aria-label={t('feedback.waiting')} title={t('feedback.waiting')} /> : null} />
        ))}
        {failed ? (
          <p className="fp-empty" role="alert">
            {t('mod.loadError')}{' '}
            <button type="button" className="tk-more" onClick={() => setChanged(value => value + 1)}>{t('common.retry')}</button>
          </p>
        ) : !data ? <p className="fp-empty" role="status" aria-label={t('common.loading')}><Loader2 size={16} className="fp-spin" /></p>
          : data.more ? <button type="button" className="tk-more" onClick={() => setLimit(value => value + STEP)}>{t('mod.more')}</button>
            : data.items.length ? null : <p className="fp-empty">{t('feedback.empty')}</p>}
      </div>
    </>
  );
}

/** Moderación cambia el estado aquí mismo; quien envió solo lo ve. */
export function TicketStatus({ status, followUp, busy, onChange }) {
  const t = useT();
  return (
    <div className="tk-status" role="group" aria-label={t('feedback.status')}>
      {FEEDBACK_STATUSES.map(value => (
        <button key={value} type="button" className={`tk-chip is-${value}`} aria-pressed={status === value}
          disabled={busy} onClick={() => status !== value && onChange(value)}>
          {t(`feedback.statuses.${value}`)}
        </button>
      ))}
      {followUp ? (
        // Repetir el estado da por atendido lo último que escribió la persona.
        <button type="button" className="tk-chip tk-seen" disabled={busy} onClick={() => onChange(status)}>
          <Check size={12} aria-hidden="true" />
          {t('feedback.noReplyNeeded')}
        </button>
      ) : null}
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
