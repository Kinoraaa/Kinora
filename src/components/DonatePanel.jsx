import { useEffect, useState } from 'react';
import { ArrowUpRight, Check, Copy, Heart, X } from 'lucide-react';
import { DONATION_AD_URL, DONATION_COINS } from '../lib/donations';
import { useT } from '../i18n';
import { ResponsiveBanner } from './AdPanel';
import './DonatePanel.css';

export default function DonatePanel({ open, onClose }) {
  const t = useT();
  const [copied, setCopied] = useState('');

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

  useEffect(() => {
    if (!open) setCopied('');
  }, [open]);

  if (!open) return null;

  const copyAddress = async coin => {
    if (!coin.address) return;
    try {
      await navigator.clipboard.writeText(coin.address);
      setCopied(coin.id);
      window.setTimeout(() => setCopied(current => (current === coin.id ? '' : current)), 1800);
    } catch {
      /* sin permiso de portapapeles: la dirección sigue visible para copiarla */
    }
  };

  return (
    <div className="donate" role="dialog" aria-modal="true" aria-labelledby="donate-title">
      <button type="button" className="donate__backdrop" aria-label={t('common.close')} onClick={onClose} />
      <div className="donate__card">
        <header className="donate__head">
          <div className="donate__head-row">
            <div>
              <span className="donate__eyebrow">
                <Heart size={13} />
                {t('donate.eyebrow')}
              </span>
              <h2 id="donate-title">{t('donate.title')}</h2>
              <p>{t('donate.lead')}</p>
            </div>
            <button type="button" className="donate__close" onClick={onClose} aria-label={t('common.close')}>
              <X size={18} />
            </button>
          </div>
          <div className="donate__ad">
            <p id="donate-ad-description">{t('donate.adLead')}</p>
            <a
              className="donate__ad-button"
              href={DONATION_AD_URL}
              target="_blank"
              rel="sponsored noopener"
              aria-describedby="donate-ad-description"
              referrerPolicy="origin"
            >
              {t('donate.adButton')}
              <ArrowUpRight size={16} aria-hidden="true" />
              <span className="donate__ad-shine" aria-hidden="true" />
            </a>
          </div>
        </header>

        <div className="donate__grid">
          {DONATION_COINS.map(coin => (
            <article key={coin.id} className="donate__coin" data-ready={coin.address ? '' : undefined}>
              <div className="donate__coin-head">
                <span className="donate__symbol">{coin.symbol}</span>
                <span className="donate__network">{coin.network}</span>
              </div>

              <div className="donate__qr">
                {coin.qr ? (
                  <img src={coin.qr} alt={`QR · ${coin.symbol}`} loading="lazy" />
                ) : (
                  <span className="donate__qr-empty">{t('donate.qrPending')}</span>
                )}
              </div>

              <div className="donate__addr">
                <span>{t('donate.address')}</span>
                <code>{coin.address || t('donate.pending')}</code>
              </div>

              <button type="button" className="donate__copy" disabled={!coin.address} onClick={() => copyAddress(coin)}>
                {copied === coin.id ? <Check size={13} /> : <Copy size={13} />}
                {copied === coin.id ? t('donate.copied') : t('donate.copy')}
              </button>
            </article>
          ))}
        </div>

        <ResponsiveBanner className="donate__banner" />

        <p className="donate__note">{t('donate.note')}</p>
      </div>
    </div>
  );
}
