import { Tv } from 'lucide-react';
import { useT } from '../i18n';
import { useTvMode } from '../lib/tvMode';

export default function TvModeToggle() {
  const t = useT();
  const { active, fixed, toggle } = useTvMode();
  const label = t('nav.tvMode');
  if (fixed) return null;
  return (
    <button type="button" className="topbar__icon tv-mode-toggle" aria-label={label} title={label} aria-pressed={active} onClick={toggle}>
      <Tv size={18} aria-hidden="true" />
    </button>
  );
}
