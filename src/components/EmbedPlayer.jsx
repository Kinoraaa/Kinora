import { useEffect, useState } from 'react';
import { RefreshCw, ShieldAlert } from 'lucide-react';
import { useT } from '../i18n';
import Psalm91 from './Psalm91';
import './EmbedPlayer.css';

// Permisos mínimos: sin notificaciones, cámara, pagos ni geolocalización.
// Los hosters admitidos detectan `sandbox` y dejan de reproducir, así que el
// filtro de anuncios se hace en el servidor (solo hosters revisados, dood fuera).
const ALLOW = 'autoplay; fullscreen; encrypted-media; picture-in-picture';

/**
 * Último recurso: el reproductor del propio hoster en un iframe. Lo usa
 * WatchView solo cuando ningún proveedor dio un stream directo.
 */
export default function EmbedPlayer({ embeds, title, audioLang, availableLangs, onAudioLangChange }) {
  const t = useT();
  const [index, setIndex] = useState(0);
  const list = Array.isArray(embeds) ? embeds : [];
  const key = list.join('|');

  useEffect(() => setIndex(0), [key]);

  const url = list[Math.min(index, list.length - 1)];
  if (!url) return null;
  const hasNext = index < list.length - 1;

  return (
    <div className="embed-player">
      <div className="embed-player__frame">
        <Psalm91 />
        <iframe
          key={url}
          src={url}
          title={title || 'Kinora'}
          allow={ALLOW}
          allowFullScreen
          referrerPolicy="origin"
          loading="eager"
        />
      </div>
      <div className="embed-player__bar">
        <span className="embed-player__notice">
          <ShieldAlert size={15} aria-hidden="true" />
          {t('player.embedNotice')}
        </span>
        {list.length > 1 && (
          <span className="embed-player__count">
            {t('player.embedLabel', { n: index + 1, total: list.length })}
          </span>
        )}
        {onAudioLangChange && availableLangs?.length > 1 && (
          <select
            className="embed-player__lang"
            value={audioLang}
            aria-label={t('player.langAudio')}
            onChange={event => onAudioLangChange(event.target.value)}
          >
            {availableLangs.map(lang => (
              <option key={lang.code} value={lang.code}>{t(lang.labelKey)}</option>
            ))}
          </select>
        )}
        {hasNext && (
          <button type="button" className="embed-player__next" onClick={() => setIndex(value => value + 1)}>
            <RefreshCw size={14} aria-hidden="true" />
            {t('player.embedNext')}
          </button>
        )}
      </div>
    </div>
  );
}
