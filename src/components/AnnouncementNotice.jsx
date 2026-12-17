import { ArrowUpRight, Clapperboard, Megaphone, MessageSquare, Play, Sparkles } from 'lucide-react';
import { useT } from '../i18n';
import { posterImage } from '../lib/announcements';
import { NoticeMessage } from './DownloadNotice';
import './DownloadNotice.css';

const ICONS = { changelog: Sparkles, general: Megaphone, premiere: Clapperboard };
const EYEBROWS = { changelog: 'notifications.changelog', general: 'notifications.announcement', premiere: 'notifications.premiere' };

/**
 * Anuncio global de la campana: changelog (con feedback), general (con enlace interno)
 * o estreno (portada de TMDB + botón que abre la ficha).
 */
export default function AnnouncementNotice({ kind, title, message, link, image, time, onFeedback, onLink }) {
  const t = useT();
  const type = ICONS[kind] ? kind : 'general';
  const Icon = ICONS[type];
  const poster = type === 'premiere' ? posterImage(image) : '';
  const showFeedback = type === 'changelog' && onFeedback;
  const showLink = Boolean(link) && onLink;
  const premiere = type === 'premiere';

  return (
    <div className="download-notice announcement-notice" data-kind={type} data-poster={poster ? '' : undefined}>
      {poster ? (
        <button type="button" className="announcement-notice__poster" onClick={showLink ? onLink : undefined}
          disabled={!showLink} aria-label={title ? t('notifications.watchTitle', { title }) : t('notifications.watchNow')}>
          <img src={poster} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" />
          {showLink && <span className="announcement-notice__play" aria-hidden="true"><Play size={16} /></span>}
        </button>
      ) : (
        <span className="announcement-notice__icon" aria-hidden="true"><Icon size={19} /></span>
      )}
      <div className="download-notice__copy">
        <span className="announcement-notice__eyebrow">{t(EYEBROWS[type])}</span>
        {title && <strong className="download-notice__title">{title}</strong>}
        {message && <NoticeMessage text={message} />}
        {(time || showFeedback || showLink) && (
          <div className="download-notice__footer">
            {time && <span className="download-notice__time">{time}</span>}
            <div className="download-notice__actions">
              {showFeedback && (
                <button type="button" className="download-notice__action" onClick={onFeedback} aria-haspopup="dialog">
                  <MessageSquare size={13} aria-hidden="true" />
                  {t('notifications.giveFeedback')}
                </button>
              )}
              {showLink && (
                <button type="button" className="download-notice__action" data-primary={premiere ? '' : undefined}
                  onClick={onLink}>
                  {premiere && <Play size={13} aria-hidden="true" />}
                  {t(premiere ? 'notifications.watchNow' : 'notifications.openLink')}
                  {!premiere && <ArrowUpRight size={14} aria-hidden="true" />}
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
