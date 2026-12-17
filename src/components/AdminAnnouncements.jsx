import { useEffect, useState } from 'react';
import { BellRing, Clapperboard, Megaphone, RotateCcw, Search, Sparkles, Trash2, X } from 'lucide-react';
import { useT } from '../i18n';
import { useRelativeTime } from '../lib/relativeTime';
import { APP_RELEASE_PUBLISHED } from '../lib/appDownloads';
import {
  ANNOUNCEMENT_KINDS, ANNOUNCEMENT_LIMITS, internalPath, posterImage, requestAnnouncements
} from '../lib/announcements';
import { api } from '../lib/media';
import { mediaOf, pathFor } from '../lib/routes';
import AnnouncementNotice from './AnnouncementNotice';

const KIND_ICONS = { changelog: Sparkles, general: Megaphone, premiere: Clapperboard };
const SEARCH_DELAY = 350;
const MAX_RESULTS = 8;
const noop = () => {};

/** Ruta de la ficha con el id de TMDB, para abrir siempre ese título exacto. */
function premiereLink(item, t) {
  if (!item?.id) return '';
  return `${pathFor({ name: 'title', item }, t)}?id=${item.id}`;
}

/** Buscador de pelis/series para el anuncio de estreno: rellena portada, título y enlace. */
function TitlePicker({ picked, onPick, onClear }) {
  const t = useT();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState([]);
  const [state, setState] = useState('idle');

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setResults([]);
      setState('idle');
      return undefined;
    }
    const controller = new AbortController();
    setState('loading');
    const timer = setTimeout(() => {
      api('/api/search', { q, type: 'all', audio: 'all', page: 1, mode: 'title' }, controller.signal)
        .then(data => {
          const items = (data?.results ?? []).filter(item => posterImage(item.poster)).slice(0, MAX_RESULTS);
          setResults(items);
          setState(items.length ? 'done' : 'empty');
        })
        .catch(() => { if (!controller.signal.aborted) setState('error'); });
    }, SEARCH_DELAY);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  if (picked) {
    return (
      <div className="mod-announce__picked">
        <img src={posterImage(picked.poster)} alt="" width="46" height="69" loading="lazy" />
        <span>
          <strong>{picked.title}</strong>
          <small>{[t(mediaOf(picked) === 'tv' ? 'home.series' : 'home.movies'), picked.year].filter(Boolean).join(' · ')}</small>
        </span>
        <button type="button" className="mod__btn" onClick={() => { onClear(); setQuery(''); }}>
          <X size={14} aria-hidden="true" />
          {t('announcements.admin.premiereChange')}
        </button>
      </div>
    );
  }

  return (
    <div className="mod-download__field">
      <label htmlFor="mod-announce-title-search">{t('announcements.admin.premiereSearch')}</label>
      <div className="mod-announce__search">
        <Search size={15} aria-hidden="true" />
        <input id="mod-announce-title-search" type="search" value={query} autoComplete="off"
          placeholder={t('announcements.admin.premiereSearchPlaceholder')}
          aria-describedby="mod-announce-title-search-hint" onChange={event => setQuery(event.target.value)} />
      </div>
      <p id="mod-announce-title-search-hint" className="mod-download__hint" role="status">
        {t(state === 'loading' ? 'common.loading'
          : state === 'empty' ? 'announcements.admin.premiereNoResults'
            : state === 'error' ? 'announcements.admin.errors.unavailable'
              : 'announcements.admin.premiereSearchHint')}
      </p>
      {results.length > 0 && (
        <ul className="mod-announce__results">
          {results.map(item => (
            <li key={`${mediaOf(item)}:${item.id}`}>
              <button type="button" onClick={() => onPick(item)}>
                <img src={posterImage(item.poster)} alt="" width="46" height="69" loading="lazy" />
                <span>
                  <strong>{item.title}</strong>
                  <small>{[t(mediaOf(item) === 'tv' ? 'home.series' : 'home.movies'), item.year].filter(Boolean).join(' · ')}</small>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function errorKey(t, code) {
  const key = `announcements.admin.errors.${code}`;
  return t(key) === key ? 'announcements.admin.errors.unavailable' : key;
}

function Composer({ onPublished }) {
  const t = useT();
  const [kind, setKind] = useState('premiere');
  const [title, setTitle] = useState('');
  const [message, setMessage] = useState('');
  const [link, setLink] = useState('');
  const [picked, setPicked] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const premiere = kind === 'premiere';
  const image = premiere && picked ? posterImage(picked.poster) : '';
  const linkPath = internalPath(link);
  const linkInvalid = Boolean(link.trim()) && !linkPath;
  const ready = Boolean(message.trim()) && !linkInvalid && (!premiere || (Boolean(image) && Boolean(linkPath)));

  const pick = item => {
    const media = t(mediaOf(item) === 'tv' ? 'announcements.admin.premiereSeries' : 'announcements.admin.premiereMovie');
    setPicked(item);
    setTitle(item.title.slice(0, ANNOUNCEMENT_LIMITS.title));
    setMessage(t('announcements.admin.premiereMessage', { title: item.title, media, year: item.year || '' })
      .replace(/\s*\(\)/, ''));
    setLink(premiereLink(item, t));
    setError('');
    setStatus('');
  };

  const clearPick = () => {
    setPicked(null);
    setTitle('');
    setMessage('');
    setLink('');
  };

  const edit = setter => event => {
    setter(event.target.value);
    setError('');
    setStatus('');
  };

  async function publish(event) {
    event.preventDefault();
    if (busy || !ready) return;
    setBusy(true);
    setError('');
    setStatus('');
    try {
      const result = await requestAnnouncements({ body: { action: 'publish', kind, title, message, link: linkPath, image } });
      setTitle('');
      setMessage('');
      setLink('');
      setPicked(null);
      setStatus('published');
      onPublished(result.item);
      window.dispatchEvent(new Event(APP_RELEASE_PUBLISHED));
    } catch (caught) {
      setError(caught.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="mod-download__form" aria-labelledby="mod-announce-title" aria-busy={busy} onSubmit={publish}>
      <header className="mod-download__header">
        <span className="mod-download__platform-icon"><BellRing size={20} aria-hidden="true" /></span>
        <h3 id="mod-announce-title">{t('announcements.admin.new')}</h3>
      </header>
      <fieldset disabled={busy}>
        <div className="mod-announce__kinds" role="radiogroup" aria-label={t('announcements.admin.kind')}>
          {ANNOUNCEMENT_KINDS.map(value => {
            const Icon = KIND_ICONS[value];
            return (
              <label key={value} className="mod-announce__kind" data-on={kind === value ? '' : undefined}>
                <input type="radio" name="kind" value={value} checked={kind === value}
                  onChange={() => {
                    if (value !== kind) clearPick();
                    setKind(value);
                    setError('');
                    setStatus('');
                  }} />
                <Icon size={16} aria-hidden="true" />
                <span>
                  <strong>{t(`announcements.admin.kinds.${value}`)}</strong>
                  <small>{t(`announcements.admin.kindHints.${value}`)}</small>
                </span>
              </label>
            );
          })}
        </div>
        {premiere && <TitlePicker picked={picked} onPick={pick} onClear={clearPick} />}
        {(!premiere || picked) && (<>
        <div className="mod-download__field">
          <div className="mod-download__label">
            <label htmlFor="mod-announce-heading">{t('announcements.admin.heading')}</label>
            <span aria-hidden="true">{title.length}/{ANNOUNCEMENT_LIMITS.title}</span>
          </div>
          <input id="mod-announce-heading" type="text" value={title} maxLength={ANNOUNCEMENT_LIMITS.title}
            placeholder={t(`announcements.admin.headingPlaceholder.${kind}`)}
            aria-invalid={error === 'title_too_long' || undefined} onChange={edit(setTitle)} />
        </div>
        <div className="mod-download__field">
          <div className="mod-download__label">
            <label htmlFor="mod-announce-message">{t('announcements.admin.message')}</label>
            <span aria-hidden="true">{message.length}/{ANNOUNCEMENT_LIMITS.message}</span>
          </div>
          <textarea id="mod-announce-message" rows={8} required value={message}
            maxLength={ANNOUNCEMENT_LIMITS.message} aria-describedby="mod-announce-markdown"
            aria-invalid={['message_required', 'message_too_long'].includes(error) || undefined}
            onChange={edit(setMessage)} />
          <p id="mod-announce-markdown" className="mod-download__hint">{t('download.admin.markdown')}</p>
        </div>
        <div className="mod-download__field">
          <label htmlFor="mod-announce-link">{t('announcements.admin.link')}</label>
          <input id="mod-announce-link" type="text" inputMode="url" autoCapitalize="none" spellCheck={false} dir="ltr"
            value={link} maxLength={ANNOUNCEMENT_LIMITS.link} placeholder="/sagas"
            aria-invalid={linkInvalid || error === 'invalid_link' || undefined}
            aria-describedby="mod-announce-link-hint" onChange={edit(setLink)} />
          <p id="mod-announce-link-hint" className={`mod-download__hint${linkInvalid ? ' is-error' : ''}`}>
            {t(linkInvalid ? 'announcements.admin.errors.invalid_link' : 'announcements.admin.linkHint')}
          </p>
        </div>
        {message.trim() && (
          <div className="mod-download__preview">
            <span>{t('download.admin.preview')}</span>
            <AnnouncementNotice kind={kind} title={title.trim()} message={message.trim()} link={linkPath}
              image={image} onFeedback={noop} onLink={noop} />
          </div>
        )}
        </>)}
        <div className="mod-download__actions">
          <button className="mod__btn mod__btn--primary mod-download__button" type="submit" disabled={!ready}>
            <BellRing size={16} aria-hidden="true" />
            {t('announcements.admin.publish')}
          </button>
        </div>
      </fieldset>
      {error && <p role="alert" className="mod-download__feedback is-error">{t(errorKey(t, error))}</p>}
      {status && <p role="status" className="mod-download__feedback">{t('announcements.admin.published')}</p>}
    </form>
  );
}

function RecentList({ items, onDeleted }) {
  const t = useT();
  const relative = useRelativeTime();
  const [confirm, setConfirm] = useState(0);
  const [busy, setBusy] = useState(0);
  const [error, setError] = useState('');

  async function remove(id) {
    setBusy(id);
    setError('');
    try {
      await requestAnnouncements({ body: { action: 'delete', id } });
      onDeleted(id);
      window.dispatchEvent(new Event(APP_RELEASE_PUBLISHED));
    } catch (caught) {
      setError(caught.message);
    } finally {
      setBusy(0);
      setConfirm(0);
    }
  }

  return (
    <section className="mod-download__form" aria-labelledby="mod-announce-recent">
      <header className="mod-download__header">
        <h3 id="mod-announce-recent">{t('announcements.admin.recent')}</h3>
      </header>
      {items.length ? (
        <ul className="mod-announce__list">
          {items.map(item => (
            <li key={item.id}>
              <span className="mod-download__state" data-enabled={item.kind === 'changelog' ? '' : undefined}>
                {t(`announcements.admin.kinds.${item.kind}`)}
              </span>
              {posterImage(item.image) && (
                <img className="mod-announce__thumb" src={posterImage(item.image)} alt="" loading="lazy" />
              )}
              <span className="mod-announce__summary">
                <strong>{item.title || item.message.split('\n')[0]}</strong>
                <small>{relative(item.created_at)}{item.link ? ` · ${item.link}` : ''}</small>
              </span>
              {confirm === item.id ? (
                <span className="mod-announce__confirm">
                  <button type="button" className="mod__btn mod__btn--danger" disabled={busy === item.id}
                    onClick={() => remove(item.id)}>
                    {t('announcements.admin.confirmDelete')}
                  </button>
                  <button type="button" className="mod__btn" onClick={() => setConfirm(0)}>{t('announcements.admin.cancel')}</button>
                </span>
              ) : (
                <button type="button" className="mod__btn mod-announce__delete" onClick={() => setConfirm(item.id)}
                  aria-label={t('announcements.admin.delete')} title={t('announcements.admin.delete')}>
                  <Trash2 size={15} aria-hidden="true" />
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mod-download__hint">{t('announcements.admin.empty')}</p>
      )}
      {error && <p role="alert" className="mod-download__feedback is-error">{t(errorKey(t, error))}</p>}
    </section>
  );
}

export default function AdminAnnouncements() {
  const t = useT();
  const [items, setItems] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    requestAnnouncements({ signal: controller.signal })
      .then(data => setItems(data.items))
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [attempt]);

  return (
    <>
      <Composer onPublished={item => setItems(current => [item, ...(current || [])])} />
      {items ? (
        <RecentList items={items} onDeleted={id => setItems(current => current.filter(item => item.id !== id))} />
      ) : failed ? (
        <div className="mod-download__form">
          <p role="alert">{t('announcements.admin.loadError')}</p>
          <button type="button" className="mod__btn mod-download__button"
            onClick={() => { setFailed(false); setAttempt(value => value + 1); }}>
            <RotateCcw size={15} aria-hidden="true" />
            {t('common.retry')}
          </button>
        </div>
      ) : (
        <p role="status" className="mod-download__hint">{t('common.loading')}</p>
      )}
    </>
  );
}
