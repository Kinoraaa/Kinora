import { ArrowLeft, Lock, Settings } from 'lucide-react';
import { useT } from '../i18n';
import './RestrictedView.css';

export default function RestrictedView({ onBack }) {
  const t = useT();

  return (
    <main className="restricted view">
      <div className="shell restricted__inner">
        <span className="restricted__mark" aria-hidden="true">
          <Lock size={26} />
        </span>
        <h1 className="restricted__title">{t('parental.title')}</h1>
        <p className="restricted__text">{t('parental.text')}</p>
        <div className="restricted__actions">
          <button type="button" className="btn btn--ghost" onClick={onBack}>
            <ArrowLeft size={16} />
            {t('nav.back')}
          </button>
          <button
            type="button"
            className="btn btn--play"
            onClick={() => window.dispatchEvent(new Event('kinora:settings'))}
          >
            <Settings size={16} />
            {t('settings.title')}
          </button>
        </div>
      </div>
    </main>
  );
}
