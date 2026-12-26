import { useEffect, useRef, useState } from 'react';
import { BellRing, Check, Download, Megaphone, Monitor, RotateCcw, Smartphone, Tv } from 'lucide-react';
import { useT } from '../i18n';
import { ADMIN_DOWNLOADS_PATH, APP_PLATFORMS, APP_RELEASE_PUBLISHED, requestDownloads } from '../lib/appDownloads';
import { ANNOUNCEMENT_LIMITS } from '../lib/announcements';
import AdminAnnouncements from './AdminAnnouncements';
import DownloadNotice from './DownloadNotice';
import './AdminDownloads.css';

const PLATFORM_ICONS = { desktop: Monitor, android: Smartphone, tv: Tv };
const MESSAGE_LIMIT = ANNOUNCEMENT_LIMITS.message;

function PlatformForm({ platform, initial }) {
  const t = useT();
  const [published, setPublished] = useState(initial);
  const [url, setUrl] = useState(initial.url);
  const [enabled, setEnabled] = useState(initial.enabled);
  const [code, setCode] = useState(initial.code || '');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const urlInput = useRef(null);
  const codeInput = useRef(null);
  const prefix = `mod-download-${platform}`;
  const announce = enabled && Boolean(message.trim());
  const PlatformIcon = PLATFORM_ICONS[platform];
  const SubmitIcon = announce ? BellRing : Check;

  async function save(restore = false) {
    if (busy) return;
    setBusy(true);
    setError('');
    setStatus('');
    try {
      const result = await requestDownloads(ADMIN_DOWNLOADS_PATH, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          platform, revision: published.revision, restore, url, enabled, code,
          message: announce ? message : ''
        })
      });
      setPublished(result.entry);
      setUrl(result.entry.url);
      setCode(result.entry.code || '');
      setEnabled(result.entry.enabled);
      setMessage('');
      setStatus(restore ? 'restored' : result.announced ? 'announced' : 'saved');
      if (result.announced) window.dispatchEvent(new Event(APP_RELEASE_PUBLISHED));
    } catch (caught) {
      if (caught.entry) setPublished(caught.entry);
      const key = `download.admin.errors.${caught.message}`;
      setError(t(key) === key ? 'unavailable' : caught.message);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (error === 'invalid_url') urlInput.current?.focus();
    if (error === 'invalid_code') codeInput.current?.focus();
  }, [error]);

  return (
    <form className="mod-download__form" aria-labelledby={`${prefix}-title`} aria-busy={busy}
      onSubmit={event => { event.preventDefault(); save(); }}>
      <header className="mod-download__header">
        <span className="mod-download__platform-icon"><PlatformIcon size={20} aria-hidden="true" /></span>
        <h3 id={`${prefix}-title`}>{t(`download.admin.${platform}`)}</h3>
        <span className="mod-download__state" data-enabled={published.enabled ? '' : undefined}>
          {t(published.enabled ? 'download.admin.visible' : 'download.admin.hidden')}
        </span>
      </header>
      <fieldset disabled={busy}>
        <label className="mod-download__toggle">
          <input type="checkbox" checked={enabled} onChange={event => { setEnabled(event.target.checked); setError(''); }} />
          {t('download.admin.enable')}
        </label>
        <div className="mod-download__field">
          <label htmlFor={`${prefix}-url`}>{t('download.admin.url')}</label>
          <input ref={urlInput} id={`${prefix}-url`} type="url" name="url" autoCapitalize="none" spellCheck={false}
            value={url} required={enabled} maxLength={2048} placeholder="https://" dir="ltr"
            aria-invalid={error === 'invalid_url' || undefined}
            aria-describedby={error === 'invalid_url' ? `${prefix}-error` : undefined}
            onChange={event => { setUrl(event.target.value); setError(''); }} />
        </div>
        {platform === 'tv' && (
          <div className="mod-download__field">
            <label htmlFor={`${prefix}-code`}>{t('download.admin.code')}</label>
            <input ref={codeInput} id={`${prefix}-code`} type="text" name="code" inputMode="numeric" autoComplete="off"
              value={code} maxLength={14} dir="ltr"
              aria-invalid={error === 'invalid_code' || undefined}
              aria-describedby={`${prefix}-code-hint${error === 'invalid_code' ? ` ${prefix}-error` : ''}`}
              onChange={event => { setCode(event.target.value); setError(''); }} />
            <p id={`${prefix}-code-hint`} className="mod-download__hint">{t('download.admin.codeHint')}</p>
          </div>
        )}
        {enabled && (
          <div className="mod-download__field">
            <div className="mod-download__label">
              <label htmlFor={`${prefix}-message`}>{t('download.admin.message')}</label>
              <span aria-hidden="true">{message.length}/{MESSAGE_LIMIT}</span>
            </div>
            <textarea id={`${prefix}-message`} name="message" maxLength={MESSAGE_LIMIT} rows={6} value={message}
              aria-describedby={`${prefix}-markdown`}
              onChange={event => { setMessage(event.target.value); setError(''); }} />
            <p id={`${prefix}-markdown`} className="mod-download__hint">{t('download.admin.markdown')}</p>
            {announce && (
              <div className="mod-download__preview">
                <span>{t('download.admin.preview')}</span>
                <DownloadNotice platform={platform} message={message.trim()} />
              </div>
            )}
          </div>
        )}
        <div className="mod-download__actions">
          <button className="mod__btn mod__btn--primary mod-download__button" type="submit">
            <SubmitIcon size={16} aria-hidden="true" />
            {t(announce ? 'download.admin.publish' : 'download.admin.save')}
          </button>
          {published.previous && (
            <button className="mod__btn mod-download__button" type="button" onClick={() => save(true)}>
              <RotateCcw size={15} aria-hidden="true" />
              {t('download.admin.restore')}
            </button>
          )}
        </div>
      </fieldset>
      {error && <p id={`${prefix}-error`} role="alert" className="mod-download__feedback is-error">{t(`download.admin.errors.${error}`)}</p>}
      {status && <p role="status" className="mod-download__feedback">{t(`download.admin.${status}`)}</p>}
    </form>
  );
}

function DownloadForms() {
  const t = useT();
  const [platforms, setPlatforms] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    requestDownloads(ADMIN_DOWNLOADS_PATH, { signal: controller.signal })
      .then(data => setPlatforms(data.platforms))
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [attempt]);

  return (
    <>
      {platforms
        ? APP_PLATFORMS.map(platform => <PlatformForm key={platform} platform={platform} initial={platforms[platform]} />)
        : failed
          ? <div className="mod-download__form">
              <p role="alert">{t('download.loadError')}</p>
              <button type="button" className="mod__btn mod-download__button" onClick={() => { setFailed(false); setAttempt(value => value + 1); }}>
                <RotateCcw size={15} aria-hidden="true" />
                {t('common.retry')}
              </button>
            </div>
          : <p role="status" className="mod-download__hint">{t('common.loading')}</p>}
    </>
  );
}

const SECTIONS = [
  { key: 'announcements', icon: Megaphone, label: 'announcements.admin.tab' },
  { key: 'downloads', icon: Download, label: 'download.admin.title' }
];

export default function AdminDownloads() {
  const t = useT();
  const [section, setSection] = useState('announcements');

  return (
    <section className="mod__admin mod-download" id="mod-download-panel" role="tabpanel" aria-labelledby="mod-download-tab">
      <div className="mod-announce__sections" role="group" aria-label={t('announcements.admin.title')}>
        {SECTIONS.map(({ key, icon: Icon, label }) => (
          <button key={key} type="button" className={`mod__btn${section === key ? ' is-on' : ''}`}
            aria-pressed={section === key} onClick={() => setSection(key)}>
            <Icon size={15} aria-hidden="true" />
            {t(label)}
          </button>
        ))}
      </div>
      {section === 'announcements' ? <AdminAnnouncements /> : <DownloadForms />}
    </section>
  );
}
