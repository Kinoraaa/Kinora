import { useState } from 'react';
import { useT } from '../i18n';
import { AD_CREATIVES, useMediaQuery } from '../lib/ads';
import AdFrame from './AdFrame';
import './Ads.css';

/**
 * Banner horizontal que se adapta al ancho: 728×90 en escritorio, 468×60 en
 * tablet y 320×50 en móvil. Para el final de listas y debajo de paneles.
 */
export function ResponsiveBanner({ className = '' }) {
  const t = useT();
  const wide = useMediaQuery('(min-width: 800px)');
  const medium = useMediaQuery('(min-width: 520px)');
  const creative = wide ? AD_CREATIVES.leaderboard : medium ? AD_CREATIVES.halfBanner : AD_CREATIVES.mobile;
  return (
    <AdPanel key={creative.key} snug className={`adpanel--banner${className ? ` ${className}` : ''}`}
      creative={creative} fallbacks={creative === AD_CREATIVES.mobile ? [] : [AD_CREATIVES.mobile]}
      label={t('ads.label')} />
  );
}

/**
 * Panel publicitario con el lenguaje visual de Kinora: cristal azul, etiqueta
 * discreta y la creatividad centrada. Si la red no entrega, el panel completo
 * desaparece (no queda un hueco con borde).
 *
 * `fallbacks`: otros formatos que se prueban, en orden, si el principal no se
 * rellena; el panel solo se retira cuando ninguno entrega.
 */
export default function AdPanel({
  creative,
  fallbacks = [],
  fillTimeout,
  label = 'Publicidad',
  media = '',
  className = '',
  /** La caja mide lo que el anuncio que haya entrado, sin márgenes a los lados. */
  snug = false,
  /** Avisa cuando ningún formato se rellena y el panel se retira. */
  onEmpty
}) {
  const chain = [creative, ...fallbacks].filter(entry => entry?.key);
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState('pending');
  const current = chain[attempt];

  if (status === 'empty' || !current) return null;

  const onStatus = next => {
    if (next === 'empty' && attempt + 1 < chain.length) {
      setAttempt(attempt + 1);
      return;
    }
    setStatus(next);
    if (next === 'empty') onEmpty?.();
  };

  return (
    <aside
      className={`adpanel${status === 'filled' ? ' is-filled' : ' is-pending'}${className ? ` ${className}` : ''}`}
      style={snug ? { maxWidth: current.width + 24 } : undefined}
      aria-label={label}
    >
      <div className="adpanel__head">
        <span className="adpanel__label">{label}</span>
      </div>
      <AdFrame
        key={current.key}
        creative={current}
        media={media}
        label={label}
        onStatus={onStatus}
        {...(fillTimeout ? { fillTimeout } : {})}
      />
    </aside>
  );
}
