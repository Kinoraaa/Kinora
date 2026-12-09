import { ArrowUpRight, Megaphone, MessageSquare, Sparkles } from 'lucide-react';
import { useT } from '../i18n';
import { NoticeMessage } from './DownloadNotice';
import './DownloadNotice.css';

/** Anuncio global de la campana: changelog (con feedback) o general (con enlace interno). */
export default function AnnouncementNotice({ kind, title, message, link, time, onFeedback, onLink }) {
  const t = useT();
  const changelog = kind === 'changelog';
  const Icon = changelog ? Sparkles : Megaphone;
  const showFeedback = changelog && onFeedback;
  const showLink = Boolean(link) && onLink;

  return (
    <div className="download-notice announcement-notice" data-kind={changelog ? 'changelog' : 'general'}>
      <span className="announcement-notice__icon" aria-hidden="true"><Icon size={19} /></span>
      <div className="download-notice__copy">
        <span className="announcement-notice__eyebrow">
          {t(changelog ? 'notifications.changelog' : 'notifications.announcement')}
        </span>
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
                <button type="button" className="download-notice__action" onClick={onLink}>
                  {t('notifications.openLink')}
                  <ArrowUpRight size={14} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
