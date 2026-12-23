import { useEffect, useState } from 'react';
import { Gauge } from 'lucide-react';
import { useT } from '../i18n';
import { useTvMode } from '../lib/tvMode';

const HINT_MS = 5000;

/** «Optimizar página» en el encabezado, sin cuenta. El modo TV ya la incluye. */
export default function LiteToggle() {
  const t = useT();
  const { active: tvMode, optimized, setOptimized } = useTvMode();
  const [hint, setHint] = useState(false);

  useEffect(() => {
    if (!hint) return undefined;
    const timer = window.setTimeout(() => setHint(false), HINT_MS);
    return () => window.clearTimeout(timer);
  }, [hint]);

  if (tvMode) return null;
  const label = t('settings.optimize');
  return (
    <div className="lite-toggle">
      <button
        type="button"
        className="topbar__icon tv-mode-toggle"
        aria-label={label}
        title={label}
        aria-pressed={optimized}
        onClick={() => {
          setOptimized(!optimized);
          setHint(!optimized);
        }}
      >
        <Gauge size={18} aria-hidden="true" />
      </button>
      <span role="status">
        {hint ? (
          <span className="lite-toggle__hint">
            <strong>{label}</strong>
            {t('settings.optimizeHint')}
          </span>
        ) : null}
      </span>
    </div>
  );
}
