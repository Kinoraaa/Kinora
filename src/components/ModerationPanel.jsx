import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Ban, Check, Eye, EyeOff, FlagOff, Loader2, Pencil, Search, ShieldAlert, Trash2, X } from 'lucide-react';
import { useT } from '../i18n';
import { api } from '../lib/media';
import { useRelativeTime } from '../lib/relativeTime';
import { GifImage } from './GifPicker';
import AdminUsers from './AdminUsers';
import AdminDownloads from './AdminDownloads';
import { useAuth } from '../lib/auth';
import { useSocial } from '../lib/social';
import AdminFeedback from './AdminFeedback';
import MissingTitles from './MissingTitles';
import './ModerationControls.css';
import './ModerationPanel.css';

const VIEWS = ['all', 'reported', 'hidden', 'spoiler'];
const titles = new Map();

const titleName = (media, id) => {
  const key = `${media}:${id}`;
  if (!titles.has(key)) {
    titles.set(
      key,
      api('/api/detail', { id, media, audio: 'all' })
        .then(d => d?.title || d?.name || '')
        .catch(() => '')
    );
  }
  return titles.get(key);
};

function TitleLabel({ titleKey }) {
  const [kind, id, season, episode] = String(titleKey || '').split(':');
  const media = kind === 'tv' ? 'tv' : 'movie';
  const [name, setName] = useState('');
  useEffect(() => {
    let alive = true;
    if (id) titleName(media, id).then(n => alive && setName(n));
    return () => {
      alive = false;
    };
  }, [media, id]);
  return (
    <span className="mod__title">
      {name || `${media === 'tv' ? 'TV' : 'Movie'} #${id}`}
      {season ? ` · T${season}E${episode || 1}` : ''}
    </span>
  );
}

const leaves = (view, action) =>
  (view === 'hidden' && action === 'approve') ||
  (view === 'reported' && action === 'approve') ||
  (view === 'spoiler' && action === 'unspoiler');

export default function ModerationPanel({ open, onClose }) {
  const t = useT();
  const relative = useRelativeTime();
  const { user } = useAuth();
  const waiting = useSocial(user?.id).feedback_waiting;
  const [panel, setPanel] = useState('comments');
  const [view, setView] = useState('all');
  const [query, setQuery] = useState('');
  const [q, setQ] = useState('');
  const [items, setItems] = useState([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(null);
  const [draft, setDraft] = useState('');
  const [confirm, setConfirm] = useState(null);
  const [busy, setBusy] = useState(null);
  const reqRef = useRef(0);

  useEffect(() => {
    const timer = setTimeout(() => setQ(query.trim()), 300);
    return () => clearTimeout(timer);
  }, [query]);

  const load = useCallback(
    async (offset = 0) => {
      const req = ++reqRef.current;
      setLoading(true);
      setError('');
      try {
        const params = new URLSearchParams({ view, q, offset: String(offset) });
        const res = await fetch(`/api/mod/comments?${params}`, { credentials: 'same-origin' });
        const data = await res.json().catch(() => ({}));
        if (req !== reqRef.current) return;
        if (!res.ok || !data.ok) throw new Error(data.error || 'load');
        setItems(prev => (offset ? [...prev, ...data.items] : data.items));
        setMore(Boolean(data.more));
      } catch {
        if (req === reqRef.current) setError('load');
      } finally {
        if (req === reqRef.current) setLoading(false);
      }
    },
    [view, q]
  );

  useEffect(() => {
    if (open && panel === 'comments') load(0);
  }, [open, panel, load]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      // Con un chat abierto encima, Escape solo minimiza el chat.
      if (event.key === 'Escape' && !document.querySelector('.fp')) onClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const act = async (item, action, body) => {
    setBusy(item.id);
    setError('');
    try {
      const res = await fetch('/api/mod/comments', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: item.id, action, body })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) throw new Error(data.error || 'action');
      setItems(prev =>
        action === 'delete' || leaves(view, action)
          ? prev.filter(x => x.id !== item.id)
          : prev.map(x => (x.id === item.id ? data.comment : x))
      );
      setEditing(null);
      setConfirm(null);
    } catch {
      setError('action');
    } finally {
      setBusy(null);
    }
  };

  const row = item => {
    const spoiler = item.tags?.includes('spoiler');
    const working = busy === item.id;
    return (
      <li key={item.id} className={`mod__item${item.status !== 'visible' ? ' is-muted' : ''}`}>
        <div className="mod__meta">
          {item.author.avatar ? (
            <img className="mod__avatar" src={item.author.avatar} alt="" loading="lazy" />
          ) : (
            <span className="mod__avatar mod__avatar--empty">{(item.author.name || '?').slice(0, 1)}</span>
          )}
          <div className="mod__who">
            <strong>{item.author.name || item.author.id}</strong>
            {item.author.username ? <span>@{item.author.username}</span> : null}
          </div>
          <span className="mod__time">{relative(item.created_at)}</span>
        </div>

        <div className="mod__where">
          <TitleLabel titleKey={item.title_key} />
          {item.parent_id ? <em>{t('mod.reply')}</em> : null}
          {item.status === 'hidden' ? <span className="mod__chip mod__chip--warn">{t('mod.hidden')}</span> : null}
          {item.status === 'pending' ? <span className="mod__chip">{t('mod.pending')}</span> : null}
          {item.reports ? (
            <span className="mod__chip mod__chip--danger">{t('mod.reports', { n: item.reports })}</span>
          ) : null}
          {spoiler ? <span className="mod__chip mod__chip--spoiler">{t('comments.tag.spoiler')}</span> : null}
          {item.edited ? <span className="mod__chip">{t('mod.edited')}</span> : null}
        </div>

        {editing === item.id ? (
          <div className="mod__edit">
            <textarea value={draft} onChange={e => setDraft(e.target.value)} maxLength={1200} rows={3} autoFocus />
            <div className="mod__actions">
              <button
                type="button"
                className="mod__btn mod__btn--primary"
                disabled={working}
                onClick={() => act(item, 'edit', draft)}
              >
                <Check size={14} />
                {t('mod.save')}
              </button>
              <button type="button" className="mod__btn" onClick={() => setEditing(null)}>
                {t('mod.cancel')}
              </button>
            </div>
          </div>
        ) : (
          <>
            {item.body ? <p className="mod__body">{item.body}</p> : null}
            {item.gif ? <GifImage id={item.gif} className="mod__gif" /> : null}
            <div className="mod__actions">
              <button
                type="button"
                className="mod__btn"
                disabled={working}
                onClick={() => {
                  setEditing(item.id);
                  setDraft(item.body || '');
                  setConfirm(null);
                }}
              >
                <Pencil size={14} />
                {t('mod.edit')}
              </button>
              <button
                type="button"
                className={`mod__btn${spoiler ? ' is-on' : ''}`}
                disabled={working}
                onClick={() => act(item, spoiler ? 'unspoiler' : 'spoiler')}
              >
                <EyeOff size={14} />
                {t(spoiler ? 'mod.unspoiler' : 'mod.spoiler')}
              </button>
              {item.status === 'visible' ? (
                <button type="button" className="mod__btn" disabled={working} onClick={() => act(item, 'hide')}>
                  <Ban size={14} />
                  {t('mod.hide')}
                </button>
              ) : (
                <button type="button" className="mod__btn" disabled={working} onClick={() => act(item, 'approve')}>
                  <Eye size={14} />
                  {t('mod.approve')}
                </button>
              )}
              {item.reports && item.status === 'visible' ? (
                <button type="button" className="mod__btn" disabled={working} onClick={() => act(item, 'approve')}>
                  <FlagOff size={14} />
                  {t('mod.dismiss')}
                </button>
              ) : null}
              <button
                type="button"
                className={`mod__btn mod__btn--danger${confirm === item.id ? ' is-on' : ''}`}
                disabled={working}
                onClick={() => (confirm === item.id ? act(item, 'delete') : setConfirm(item.id))}
              >
                {working ? <Loader2 size={14} className="mod__spin" /> : <Trash2 size={14} />}
                {confirm === item.id ? t('mod.confirmDelete') : t('mod.delete')}
              </button>
            </div>
          </>
        )}
      </li>
    );
  };

  return createPortal(
    <div className="mod" role="dialog" aria-modal="true" aria-labelledby="mod-title">
      <button type="button" className="mod__backdrop" aria-label={t('mod.close')} onClick={onClose} />
      <div className="mod__card">
        <header className="mod__head">
          <div>
            <p className="mod__eyebrow">
              <ShieldAlert size={13} />
              {t('mod.eyebrow')}
            </p>
            <h2 id="mod-title">{t({
              missing: 'mod.missingTitles',
              downloads: 'announcements.admin.title',
              feedback: 'feedback.title'
            }[panel] || 'mod.title')}</h2>
          </div>
          <button type="button" className="mod__close" onClick={onClose} aria-label={t('mod.close')}>
            <X size={18} />
          </button>
        </header>

        <div className="mod__panels" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={panel === 'comments'}
            className={panel === 'comments' ? 'is-on' : ''}
            onClick={() => setPanel('comments')}
          >
            Comentarios
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={panel === 'users'}
            className={panel === 'users' ? 'is-on' : ''}
            onClick={() => setPanel('users')}
          >
            Usuarios
          </button>
          <button
            type="button"
            id="mod-missing-tab"
            role="tab"
            aria-controls="mod-missing-panel"
            aria-selected={panel === 'missing'}
            className={panel === 'missing' ? 'is-on' : ''}
            onClick={() => setPanel('missing')}
          >
            {t('mod.missingTitles')}
          </button>
          <button
            type="button"
            id="mod-download-tab"
            role="tab"
            aria-controls="mod-download-panel"
            aria-selected={panel === 'downloads'}
            className={panel === 'downloads' ? 'is-on' : ''}
            onClick={() => setPanel('downloads')}
          >
            {t('announcements.admin.title')}
          </button>
          <button type="button" id="mod-feedback-tab" role="tab" aria-controls="mod-feedback-panel"
            aria-selected={panel === 'feedback'} className={panel === 'feedback' ? 'is-on' : ''}
            onClick={() => setPanel('feedback')}>
            {t('feedback.title')}
            {waiting ? <span className="mod__chip mod__count">{waiting > 99 ? '99+' : waiting}</span> : null}
          </button>
        </div>

        {panel === 'users' ? (
          <AdminUsers />
        ) : panel === 'missing' ? (
          <MissingTitles />
        ) : panel === 'downloads' ? (
          <AdminDownloads />
        ) : panel === 'feedback' ? (
          <AdminFeedback />
        ) : (
          <>

        <div className="mod__tools">
          <div className="mod__tabs" role="tablist">
            {VIEWS.map(v => (
              <button
                key={v}
                type="button"
                role="tab"
                aria-selected={view === v}
                className={view === v ? 'is-on' : ''}
                onClick={() => setView(v)}
              >
                {t(`mod.views.${v}`)}
              </button>
            ))}
          </div>
          <label className="mod__search">
            <Search size={15} />
            <input
              type="search"
              value={query}
              maxLength={60}
              onChange={e => setQuery(e.target.value)}
              placeholder={t('mod.search')}
            />
          </label>
        </div>

        {error ? <p className="mod__error">{t(error === 'load' ? 'mod.loadError' : 'mod.error')}</p> : null}

        <ul className="mod__list">
          {items.map(row)}
          {loading ? (
            <li className="mod__state">
              <Loader2 size={18} className="mod__spin" />
            </li>
          ) : null}
          {!loading && !items.length ? <li className="mod__state">{t('mod.empty')}</li> : null}
          {more && !loading ? (
            <li className="mod__state">
              <button type="button" className="mod__btn" onClick={() => load(items.length)}>
                {t('mod.more')}
              </button>
            </li>
          ) : null}
        </ul>
          </>
        )}
      </div>
    </div>,
    document.body
  );
}
