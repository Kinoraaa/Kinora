import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { Clock3, Download, Monitor, RotateCcw, Smartphone, Tv, X } from 'lucide-react';
import { useT } from '../i18n';
import { APP_PLATFORMS, requestDownloads } from '../lib/appDownloads';
import './DownloadPanel.css';

const ICONS = { desktop: Monitor, android: Smartphone, tv: Tv };

export default function DownloadPanel({ open, onClose }) {
  const t = useT();
  const [platforms, setPlatforms] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!open) return undefined;
    const controller = new AbortController();
    requestDownloads('/api/app-downloads', { signal: controller.signal, credentials: 'omit' })
      .then(data => setPlatforms(data.platforms))
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [open, attempt]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      if (event.key === 'Escape') onClose?.();
    };
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    document.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = previous;
      document.removeEventListener('keydown', onKey);
    };
  }, [open, onClose]);

  if (!open) return null;

  return createPortal(
    <div className="getapp" role="dialog" aria-modal="true" aria-labelledby="getapp-title">
      <button type="button" className="getapp__backdrop" aria-label={t('common.close')} onClick={onClose} />
      <div className="getapp__card">
        <header className="getapp__head">
          <div>
            <span className="getapp__eyebrow">
              <Download size={13} />
              {t('download.eyebrow')}
            </span>
            <h2 id="getapp-title">{t('download.title')}</h2>
            <p>{t('download.lead')}</p>
          </div>
          <button type="button" className="getapp__close" onClick={onClose} aria-label={t('common.close')}>
            <X size={18} />
          </button>
        </header>

        {platforms ? (
          <div className="getapp__grid">
            {APP_PLATFORMS.map(id => {
              const Icon = ICONS[id];
              const href = platforms[id]?.enabled ? platforms[id].url : '';
              return (
                <article key={id} className="getapp__item" data-ready={href ? '' : undefined}>
                  <div className="getapp__top">
                    <span className="getapp__icon">
                      <Icon size={26} strokeWidth={1.8} />
                    </span>
                    {href && platforms[id].code ? (
                      <p className="getapp__code">
                        <span>{t('download.code')}</span>
                        <strong dir="ltr">{platforms[id].code}</strong>
                      </p>
                    ) : null}
                  </div>
                  <div className="getapp__copy">
                    <h3>{t(`download.${id}`)}</h3>
                    <p>{t(`download.${id}Text`)}</p>
                  </div>
                  {href ? (
                    <a className="getapp__btn" href={href} target="_blank" rel="noopener noreferrer"
                      download={id === 'desktop' ? '' : undefined}>
                      <Download size={13} />
                      {t('download.get')}
                    </a>
                  ) : (
                    <span className="getapp__btn" aria-disabled="true">
                      <Clock3 size={13} />
                      {t('download.soon')}
                    </span>
                  )}
                </article>
              );
            })}
          </div>
        ) : failed ? (
          <div className="getapp__note" role="alert">
            <p>{t('download.loadError')}</p>
            <button type="button" className="getapp__btn" onClick={() => { setFailed(false); setAttempt(value => value + 1); }}>
              <RotateCcw size={14} aria-hidden="true" />
              {t('common.retry')}
            </button>
          </div>
        ) : <p className="getapp__note" role="status">{t('common.loading')}</p>}
      </div>
    </div>,
    document.body
  );
}
