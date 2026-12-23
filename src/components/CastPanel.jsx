import { useState } from 'react';
import { Cast, Pause, Play, RotateCcw, RotateCw, Volume2, VolumeX } from 'lucide-react';
import { useT } from '../i18n';
import { castControls } from '../lib/cast';
import { formatClock } from '../lib/watchParty';
import './CastPanel.css';

/** Control remoto que ocupa el reproductor mientras el video se ve en la TV. */
export default function CastPanel({ device, media, live, poster }) {
  const t = useT();
  const [dragging, setDragging] = useState(null);
  const time = dragging ?? media.time;
  const seekable = !live && media.duration > 0;
  const commit = () => {
    if (dragging === null) return;
    castControls.seek(dragging);
    setDragging(null);
  };
  return (
    <div className="cast-panel" role="group" aria-label={t('player.castingTo', { device })}>
      {poster ? <div className="cast-panel__bg" style={{ backgroundImage: `url(${poster})` }} aria-hidden /> : null}
      <p className="cast-panel__device" role="status">
        <Cast size={18} aria-hidden />
        <span>{t('player.castingTo', { device })}</span>
      </p>
      <div className="cast-panel__main">
        {seekable ? (
          <button type="button" className="stream-player__btn" aria-label={t('player.back10')} onClick={() => castControls.seek(media.time - 10)}>
            <RotateCcw size={20} />
          </button>
        ) : null}
        <button
          type="button"
          className={`cast-panel__play${media.buffering ? ' is-loading' : ''}`}
          aria-label={media.paused ? t('player.play') : t('player.pause')}
          onClick={castControls.toggle}
        >
          {media.paused ? <Play size={26} fill="currentColor" strokeWidth={0} /> : <Pause size={26} fill="currentColor" strokeWidth={0} />}
        </button>
        {seekable ? (
          <button type="button" className="stream-player__btn" aria-label={t('player.forward10')} onClick={() => castControls.seek(media.time + 10)}>
            <RotateCw size={20} />
          </button>
        ) : null}
      </div>
      {seekable ? (
        <div className="cast-panel__time">
          <span>{formatClock(time)}</span>
          <input
            type="range"
            className="stream-player__range"
            min={0}
            max={Math.floor(media.duration)}
            step={1}
            value={Math.floor(time)}
            style={{ '--sp-vol': `${(time / media.duration) * 100}%` }}
            aria-label={t('player.playing')}
            aria-valuetext={formatClock(time)}
            onChange={event => setDragging(Number(event.target.value))}
            onPointerUp={commit}
            onKeyUp={commit}
            onBlur={commit}
          />
          <span>{formatClock(media.duration)}</span>
        </div>
      ) : null}
      <div className="cast-panel__foot">
        <button type="button" className="stream-player__btn" aria-label={media.muted ? t('player.unmute') : t('player.mute')} onClick={castControls.mute}>
          {media.muted ? <VolumeX size={17} /> : <Volume2 size={17} />}
        </button>
        <input
          type="range"
          className="stream-player__range"
          min={0}
          max={1}
          step={0.05}
          value={media.muted ? 0 : media.volume}
          style={{ '--sp-vol': `${media.muted ? 0 : media.volume * 100}%` }}
          aria-label={t('player.volume')}
          onChange={event => castControls.volume(Number(event.target.value))}
        />
        <button type="button" className="cast-panel__stop" onClick={castControls.stop}>
          {t('player.castStop')}
        </button>
      </div>
    </div>
  );
}
