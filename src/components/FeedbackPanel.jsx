import { useEffect, useId, useRef, useState } from 'react';
import { Check, MessageCircle, Search, Send, X } from 'lucide-react';
import { useT } from '../i18n';
import { AUDIO_LANGS, labelForLang, streamLangFor } from '../lib/audioLangs';
import { metadataLocale } from '../lib/media';
import { FEEDBACK_CATEGORIES, FEEDBACK_PATH, feedbackRequest, ticketChat } from '../lib/feedback';
import { openFriends, refreshSocial, useSocial } from '../lib/social';
import { tmdbSize } from '../lib/tmdbImage';
import FilterSelect from './FilterSelect';
import './DownloadPanel.css';
import './ModerationControls.css';
import './FeedbackPanel.css';

const MESSAGE_LIMIT = 1200;

export default function FeedbackPanel({ userId, onClose, audioLanguage, onLogin }) {
  const t = useT();
  const { tickets } = useSocial(userId);
  const id = useId();
  const dialog = useRef(null);
  const searchJob = useRef(null);
  const [category, setCategory] = useState('feedback');
  const [message, setMessage] = useState('');
  const [audio, setAudio] = useState(() => streamLangFor(audioLanguage));
  const [query, setQuery] = useState('');
  const [results, setResults] = useState(null);
  const [selection, setSelection] = useState(null);
  const [manual, setManual] = useState(false);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(0);
  const [error, setError] = useState('');
  const content = category === 'content';

  useEffect(() => {
    if (!dialog.current.open) dialog.current.showModal();
    return () => searchJob.current?.abort();
  }, []);

  function resetSearch() {
    searchJob.current?.abort();
    setSearching(false);
    setSearchError(false);
    setResults(null);
    setSelection(null);
    setManual(false);
    setError('');
  }

  async function search(event) {
    event.preventDefault();
    resetSearch();
    const controller = new AbortController();
    searchJob.current = controller;
    setSearching(true);
    const params = new URLSearchParams({ q: query.trim(), ui_lang: metadataLocale() });
    try {
      const data = await feedbackRequest(`${FEEDBACK_PATH}/search?${params}`, { signal: controller.signal });
      if (!controller.signal.aborted) setResults(data.items);
    } catch (caught) {
      if (controller.signal.aborted) return;
      if (caught.message === 'auth_required') onLogin();
      else setSearchError(true);
    } finally {
      if (!controller.signal.aborted) setSearching(false);
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    if (content && !selection && (!manual || !query.trim())) {
      setError('choose_title');
      dialog.current?.querySelector('input[type="search"]')?.focus();
      return;
    }
    if (content && !audio) {
      setError('invalid_audio');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const data = await feedbackRequest(FEEDBACK_PATH, { body: {
        category, message, ...(content ? {
          audio, ui_lang: metadataLocale(), title: manual ? query.trim() : undefined,
          selection: selection ? { media: selection.media, id: selection.id } : undefined
        } : {})
      } });
      setSent(data.id);
      refreshSocial().catch(() => {});
    } catch (caught) {
      if (caught.message === 'auth_required') onLogin();
      else setError(caught.message);
    } finally {
      setBusy(false);
    }
  }

  // El diálogo modal tapa todo lo demás: se cierra antes de abrir el chat.
  const openChat = id => {
    dialog.current.close();
    openFriends({ chat: ticketChat(id) });
  };

  const label = item => [t(`feedback.media.${item.media}`), item.year].filter(Boolean).join(' · ');
  const audioOptions = AUDIO_LANGS.map(item => ({ value: item.code, label: labelForLang(item.code, t) }));

  return (
    <dialog ref={dialog} className="getapp__card feedback-dialog" aria-labelledby={`${id}-title`}
      closedby="closerequest" onClose={onClose} onCancel={event => { if (busy) event.preventDefault(); }}>
      <header className="getapp__head">
        <div>
          <h1 id={`${id}-title`}>{t('feedback.title')}</h1>
          <p>{t('feedback.lead')}</p>
          {tickets.length > 0 && !sent && (
            <button type="button" className="mod__btn feedback-dialog__mine" disabled={busy}
              onClick={() => openChat(tickets[0].id)}>
              <MessageCircle size={14} aria-hidden="true" /> {t('feedback.mine')} ({tickets.length})
            </button>
          )}
        </div>
        <button className="getapp__close" type="button" autoFocus aria-label={t('common.close')}
          disabled={busy} onClick={() => dialog.current.close()}><X size={18} /></button>
      </header>
      {sent ? (
        <div className="getapp__note feedback-dialog__sent" role="status">
          <Check size={20} aria-hidden="true" /> <span>{t('feedback.sent')}</span>
          <button type="button" className="getapp__btn" onClick={() => openChat(sent)}>
            <MessageCircle size={15} aria-hidden="true" /> {t('feedback.openChat')}
          </button>
        </div>
      ) : (
        <div className="feedback-dialog__fields">
          <div className="mod__tabs feedback-categories" role="group" aria-label={t('feedback.category')}>
            {FEEDBACK_CATEGORIES.map(key => (
              <button key={key} type="button" aria-pressed={category === key} disabled={busy}
                className={category === key ? 'is-on' : ''}
                onClick={() => { setCategory(key); resetSearch(); }}>{t(`feedback.categories.${key}`)}</button>
            ))}
          </div>
          {content && (
            <div className="feedback-dialog__fields">
              <search>
                <form method="get" action={`${FEEDBACK_PATH}/search`} onSubmit={search} aria-label={t('feedback.search')}>
                  <label htmlFor={`${id}-query`}>{t('feedback.titleField')}</label>
                  <div className="feedback-dialog__search">
                    <input id={`${id}-query`} name="q" type="search" dir="auto" value={query} required
                      maxLength={160} disabled={busy} aria-invalid={error === 'choose_title' || undefined}
                      onChange={event => { setQuery(event.target.value); resetSearch(); }} />
                    <button type="submit" className="getapp__btn" disabled={busy || searching}>
                      <Search size={15} aria-hidden="true" /> {t('feedback.search')}
                    </button>
                  </div>
                </form>
              </search>
              {searching && <p className="getapp__note" role="status">{t('common.loading')}</p>}
              {searchError && <p className="getapp__note" role="status">{t('feedback.searchError')}</p>}
              {results?.length > 0 && (
                <ul className="mod__list feedback-dialog__results" aria-label={t('feedback.results')}>
                  {results.map(item => (
                    <li key={`${item.media}:${item.id}`}>
                      <button type="button" className="mod__item feedback-dialog__result" disabled={busy}
                        aria-pressed={selection === item} onClick={() => { setSelection(item); setManual(false); setError(''); }}>
                        {item.poster && <img src={tmdbSize(item.poster, 'w154')} width="32" height="48" alt="" loading="lazy" />}
                        <span><strong dir="auto">{item.title}</strong><small>{label(item)}</small></span>
                        {selection === item && <Check size={18} aria-hidden="true" />}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {results?.length === 0 && <p className="getapp__note" role="status">{t('feedback.noMatches')}</p>}
              {(results || searchError) && (
                <button type="button" className="mod__btn feedback-dialog__manual" aria-pressed={manual}
                  disabled={busy} onClick={() => { setSelection(null); setManual(true); setError(''); }}>
                  {manual && <Check size={14} aria-hidden="true" />}{t('feedback.useTitle')}
                </button>
              )}
              <FilterSelect label={t('feedback.audio')} value={audio} options={audioOptions}
                anyLabel={t('feedback.pickAudio')} onChange={setAudio} disabled={busy} />
            </div>
          )}
          <form method="post" action={FEEDBACK_PATH} className="feedback-dialog__fields mod__edit"
            aria-labelledby={`${id}-title`} aria-busy={busy} onSubmit={submit}>
            <div>
              <label htmlFor={`${id}-message`}>{t(content ? 'feedback.optionalMessage' : 'feedback.message')}</label>
              <textarea id={`${id}-message`} name="message" rows={4} maxLength={MESSAGE_LIMIT} dir="auto"
                value={message} required={!content} disabled={busy}
                onChange={event => { setMessage(event.target.value); setError(''); }} />
            </div>
            {error && (
              <p className="mod__error" role="alert">
                {t(`feedback.errors.${['choose_title', 'invalid_title', 'invalid_audio', 'invalid_message', 'rate_limit'].includes(error) ? error : 'unavailable'}`)}
              </p>
            )}
            <button type="submit" className="getapp__btn feedback-dialog__send" disabled={busy}>
              <Send size={15} aria-hidden="true" /> {t(busy ? 'feedback.sending' : 'feedback.send')}
            </button>
          </form>
        </div>
      )}
    </dialog>
  );
}
