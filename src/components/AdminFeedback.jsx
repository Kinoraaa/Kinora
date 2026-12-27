import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Check, Loader2, MessageCircle, RotateCcw } from 'lucide-react';
import { useI18n, useT } from '../i18n';
import { labelForLang } from '../lib/audioLangs';
import {
  FEEDBACK_CATEGORIES, FEEDBACK_CHANGED, FEEDBACK_CLOSED, FEEDBACK_STATUSES, MOD_FEEDBACK_PATH,
  feedbackRequest, setFeedbackStatus, ticketChat
} from '../lib/feedback';
import { openFriends, refreshSocial } from '../lib/social';
import FilterSelect from './FilterSelect';
import { StatusChip } from './TicketChat';
import './FeedbackPanel.css';

export default function AdminFeedback() {
  const t = useT();
  const [category, setCategory] = useState('');
  const [status, setStatus] = useState('waiting');
  return (
    <div className="mod__missing-panel feedback-inbox" id="mod-feedback-panel" role="tabpanel" aria-labelledby="mod-feedback-tab">
      <div className="mod__tools">
        <FilterSelect label={t('feedback.category')} value={category} anyLabel={t('feedback.allCategories')}
          options={FEEDBACK_CATEGORIES.map(value => ({ value, label: t(`feedback.categories.${value}`) }))}
          onChange={setCategory} />
        <FilterSelect label={t('feedback.status')} value={status} anyLabel={t('feedback.allStatuses')}
          options={['waiting', ...FEEDBACK_STATUSES].map(value => ({
            value, label: t(value === 'waiting' ? 'feedback.waiting' : `feedback.statuses.${value}`)
          }))}
          onChange={setStatus} />
      </div>
      <FeedbackList key={`${category}:${status}`} category={category} status={status} />
    </div>
  );
}

function FeedbackList({ category, status }) {
  const { t, locale } = useI18n();
  const [items, setItems] = useState([]);
  const [next, setNext] = useState(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [updating, setUpdating] = useState(null);
  const [updateFailed, setUpdateFailed] = useState(false);
  const request = useRef(null);
  const failedPage = useRef(null);

  const load = useCallback(async (before = null) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setFailed(false);
    const params = new URLSearchParams({ category, status });
    if (before) params.set('before', before);
    try {
      const data = await feedbackRequest(`${MOD_FEEDBACK_PATH}?${params}`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setItems(current => before ? [...current, ...data.items] : data.items);
      setNext(data.next);
    } catch {
      if (!controller.signal.aborted) {
        failedPage.current = before;
        setFailed(true);
      }
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [category, status]);

  useEffect(() => {
    load();
    const reload = () => load();
    window.addEventListener(FEEDBACK_CHANGED, reload);
    return () => {
      window.removeEventListener(FEEDBACK_CHANGED, reload);
      request.current?.abort();
    };
  }, [load]);

  async function change(item, next) {
    setUpdating(item.id);
    setUpdateFailed(false);
    try {
      // La lista se recarga sola con el evento FEEDBACK_CHANGED.
      await setFeedbackStatus(item.id, next);
      refreshSocial().catch(() => {});
    } catch {
      setUpdateFailed(true);
    } finally {
      setUpdating(null);
    }
  }

  const formatDate = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' });
  return (
    <ul className="mod__list feedback-inbox__list" aria-busy={loading}>
      {items.map(item => (
        <li className="mod__item" key={item.id}>
          <div className="mod__meta feedback-inbox__meta">
            <div className="mod__who">
              <strong dir="auto">{item.author}</strong>
              <small dir="auto">{item.username ? `@${item.username}` : item.user_id}</small>
            </div>
            <span className="mod__chip">{t(`feedback.categories.${item.category}`)}</span>
            <time dateTime={new Date(item.created_at * 1000).toISOString()}>{formatDate.format(item.created_at * 1000)}</time>
          </div>
          {item.title && (
            <div className="feedback-inbox__content">
              {item.tmdb_id ? (
                <a href={`https://www.themoviedb.org/${item.media === 'tv' ? 'tv' : 'movie'}/${item.tmdb_id}`}
                  target="_blank" rel="noreferrer"><strong dir="auto">{item.title}</strong><ArrowUpRight aria-hidden="true" size={14} /></a>
              ) : <strong dir="auto">{item.title}</strong>}
              <small>{[item.media && t(`feedback.media.${item.media}`), item.year,
                labelForLang(item.audio, t), !item.tmdb_id && t('feedback.manual')].filter(Boolean).join(' · ')}</small>
            </div>
          )}
          {item.message && <p className="mod__body feedback-inbox__message" dir="auto">{item.message}</p>}
          <div className="feedback-inbox__actions">
            <StatusChip status={item.status} />
            {item.follow_up ? <span className="mod__chip mod__chip--warn">{t('feedback.wroteAgain')}</span> : null}
            <button type="button" className="mod__btn feedback-inbox__reply"
              onClick={() => openFriends({ chat: ticketChat(item.id) })}>
              <MessageCircle size={13} />
              {t('feedback.reply')}
            </button>
            {item.follow_up ? (
              <button type="button" className="mod__btn" disabled={updating !== null || loading}
                onClick={() => change(item, item.status)}>
                <Check size={13} />
                {t('feedback.noReplyNeeded')}
              </button>
            ) : null}
            <button type="button" className="mod__btn" disabled={updating !== null || loading}
              onClick={() => change(item, FEEDBACK_CLOSED.includes(item.status) ? 'review' : 'resolved')}>
              {FEEDBACK_CLOSED.includes(item.status) ? <RotateCcw size={13} /> : <Check size={13} />}
              {t(FEEDBACK_CLOSED.includes(item.status) ? 'feedback.reopen' : 'feedback.markResolved')}
            </button>
          </div>
        </li>
      ))}
      {updateFailed && <li className="mod__error" role="alert">{t('mod.error')}</li>}
      {loading ? (
        <li className="mod__state" role="status" aria-label={t('common.loading')}><Loader2 size={18} className="mod__spin" /></li>
      ) : failed ? (
        <li className="mod__state"><p role="alert">{t('mod.loadError')}</p>
          <button type="button" className="mod__btn" onClick={() => load(failedPage.current)}>{t('common.retry')}</button></li>
      ) : next ? (
        <li className="mod__state"><button className="mod__btn" type="button" disabled={updating !== null}
          onClick={() => load(next)}>{t('mod.more')}</button></li>
      ) : !items.length ? <li className="mod__state">{t('feedback.empty')}</li> : null}
    </ul>
  );
}
