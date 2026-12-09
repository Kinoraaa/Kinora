import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Check, Loader2, RotateCcw } from 'lucide-react';
import { useI18n, useT } from '../i18n';
import { labelForLang } from '../lib/audioLangs';
import { FEEDBACK_CATEGORIES, MOD_FEEDBACK_PATH, feedbackRequest } from '../lib/feedback';
import FilterSelect from './FilterSelect';
import './FeedbackPanel.css';

export default function AdminFeedback() {
  const t = useT();
  const [category, setCategory] = useState('');
  const [status, setStatus] = useState('pending');
  return (
    <div className="mod__missing-panel feedback-inbox" id="mod-feedback-panel" role="tabpanel" aria-labelledby="mod-feedback-tab">
      <div className="mod__tools">
        <FilterSelect label={t('feedback.category')} value={category} anyLabel={t('feedback.allCategories')}
          options={FEEDBACK_CATEGORIES.map(value => ({ value, label: t(`feedback.categories.${value}`) }))}
          onChange={setCategory} />
        <FilterSelect label={t('feedback.status')} value={status} anyLabel={t('feedback.allStatuses')}
          options={['pending', 'reviewed'].map(value => ({ value, label: t(`feedback.${value}`) }))}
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
  const [updated, setUpdated] = useState('');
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
    return () => request.current?.abort();
  }, [load]);

  async function review(item) {
    const reviewed = !item.reviewed_at;
    setUpdating(item.id);
    setUpdated('');
    setUpdateFailed(false);
    try {
      const data = await feedbackRequest(MOD_FEEDBACK_PATH, { body: { id: item.id, reviewed } });
      setItems(current => status ? current.filter(row => row.id !== item.id)
        : current.map(row => row.id === item.id ? { ...row, reviewed_at: data.reviewed_at } : row));
      setUpdated(reviewed ? 'reviewed' : 'pending');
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
            <span className="mod__chip">{t(item.reviewed_at ? 'feedback.reviewed' : 'feedback.pending')}</span>
            <button type="button" className="mod__btn" disabled={updating !== null || loading}
              onClick={() => review(item)}>
              {item.reviewed_at ? <RotateCcw size={13} /> : <Check size={13} />}
              {t(item.reviewed_at ? 'feedback.reopen' : 'feedback.markReviewed')}
            </button>
          </div>
        </li>
      ))}
      {updated && <li className="feedback-inbox__update" role="status">{t(`feedback.${updated}`)}</li>}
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
