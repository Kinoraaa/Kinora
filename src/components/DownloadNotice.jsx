import { useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { useT } from '../i18n';
import MiniMarkdown from './MiniMarkdown';
import './DownloadNotice.css';

const CLAMP_CHARS = 220;
const CLAMP_LINES = 4;

/** Texto del aviso; si es largo se recorta con «Ver más». */
export function NoticeMessage({ text }) {
  const t = useT();
  const [expanded, setExpanded] = useState(false);
  const long = text.length > CLAMP_CHARS || text.split('\n').length > CLAMP_LINES;
  return (
    <>
      <MiniMarkdown text={text}
        className={`download-notice__message${long && !expanded ? ' is-clamped' : ''}`} />
      {long && (
        <button type="button" className="download-notice__more" aria-expanded={expanded}
          onClick={() => setExpanded(value => !value)}>
          {t(expanded ? 'common.less' : 'common.more')}
        </button>
      )}
    </>
  );
}

export default function DownloadNotice({ platform, message, time, onOpen }) {
  const t = useT();

  return (
    <div className="download-notice">
      <img className="download-notice__logo" src="/assets/kinora-download-notice.webp" width="40" height="40" alt="" />
      <div className="download-notice__copy">
        <strong className="download-notice__title">
          {t('notifications.appRelease', { platform: t(`download.${platform}`) })}
        </strong>
        {message && <NoticeMessage text={message} />}
        {(time || onOpen) && (
          <div className="download-notice__footer">
            {time && <span className="download-notice__time">{time}</span>}
            {onOpen && (
              <button type="button" className="download-notice__action" onClick={onOpen}>
                {t('download.open')}
                <ArrowUpRight size={14} aria-hidden="true" />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
