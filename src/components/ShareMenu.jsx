import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, Copy, Link2, Mail, MessageCircle, Send, Share2 } from 'lucide-react';
import { useT } from '../i18n';
import './ShareMenu.css';

/** Marca "X" (antes Twitter): lucide ya no incluye logos de marcas. */
const XMark = ({ size = 15 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <path d="M18.9 2H22l-6.8 7.8L23 22h-6.3l-4.9-6.4L6.2 22H3l7.3-8.4L2.4 2h6.4l4.5 5.9L18.9 2Zm-1.1 18h1.7L7.3 3.8H5.5L17.8 20Z" />
  </svg>
);

const FacebookMark = ({ size = 15 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <path d="M22 12a10 10 0 1 0-11.6 9.9v-7H7.9V12h2.5V9.9c0-2.5 1.5-3.9 3.7-3.9 1.1 0 2.2.2 2.2.2v2.4h-1.2c-1.2 0-1.6.8-1.6 1.6V12h2.7l-.4 2.9h-2.3v7A10 10 0 0 0 22 12Z" />
  </svg>
);

const PANEL_WIDTH = 306;
const PANEL_HEIGHT = 214;

/**
 * Panel para compartir un título. `variant="icon"` deja solo el icono
 * (va debajo del reproductor); `variant="button"` es el botón de la ficha.
 *
 * El panel se monta en un portal con posición fija: así no queda detrás de la
 * sinopsis ni recortado por el hero (que tiene overflow/isolation propios).
 */
export default function ShareMenu({ url = '', title = '', variant = 'button' }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState(null);
  const [copied, setCopied] = useState(false);
  const triggerRef = useRef(null);
  const panelRef = useRef(null);
  const copyTimer = useRef(0);

  const place = () => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const width = Math.min(PANEL_WIDTH, window.innerWidth - 24);
    const left = Math.max(
      12,
      Math.min(rect.right - width, window.innerWidth - width - 12)
    );
    let top = rect.bottom + 10;
    if (top + PANEL_HEIGHT > window.innerHeight - 12) {
      top = Math.max(12, rect.top - PANEL_HEIGHT - 10);
    }
    setPos({ top, left, width });
  };

  useLayoutEffect(() => {
    if (open) place();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = event => {
      const insideTrigger = triggerRef.current?.contains(event.target);
      const insidePanel = panelRef.current?.contains(event.target);
      if (!insideTrigger && !insidePanel) setOpen(false);
    };
    const onKey = event => {
      if (event.key === 'Escape') setOpen(false);
    };
    const onMove = () => setOpen(false);
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onMove, true);
    window.addEventListener('resize', onMove);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onMove, true);
      window.removeEventListener('resize', onMove);
    };
  }, [open]);

  useEffect(() => () => window.clearTimeout(copyTimer.current), []);

  if (!url) return null;

  const text = title ? `${title} · Kinora` : 'Kinora';
  const targets = [
    {
      id: 'whatsapp',
      label: 'WhatsApp',
      icon: <MessageCircle size={16} />,
      href: `https://wa.me/?text=${encodeURIComponent(`${text} ${url}`)}`
    },
    {
      id: 'telegram',
      label: 'Telegram',
      icon: <Send size={16} />,
      href: `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`
    },
    {
      id: 'x',
      label: 'X',
      icon: <XMark />,
      href: `https://twitter.com/intent/tweet?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`
    },
    {
      id: 'facebook',
      label: 'Facebook',
      icon: <FacebookMark />,
      href: `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(url)}`
    },
    {
      id: 'reddit',
      label: 'Reddit',
      icon: <MessageCircle size={16} />,
      href: `https://www.reddit.com/submit?url=${encodeURIComponent(url)}&title=${encodeURIComponent(text)}`
    },
    {
      id: 'mail',
      label: 'Email',
      icon: <Mail size={16} />,
      href: `mailto:?subject=${encodeURIComponent(text)}&body=${encodeURIComponent(url)}`
    }
  ];

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
    } catch {
      const area = document.createElement('textarea');
      area.value = url;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand('copy');
      } catch {
        /* sin portapapeles: queda el enlace visible */
      }
      area.remove();
    }
    setCopied(true);
    window.clearTimeout(copyTimer.current);
    copyTimer.current = window.setTimeout(() => setCopied(false), 1800);
  };

  const triggerClass = variant === 'icon' ? 'watch__action watch__action--icon' : 'btn btn--ghost';

  return (
    <div className="share" ref={triggerRef}>
      <button
        type="button"
        className={triggerClass}
        onClick={() => setOpen(value => !value)}
        aria-label={t('watch.share')}
        aria-expanded={open}
        data-tv-back=""
        aria-haspopup="dialog"
        title={t('watch.share')}
      >
        <Share2 size={variant === 'icon' ? 16 : 15} />
        {variant === 'icon' ? null : t('watch.share')}
      </button>

      {open && pos
        ? createPortal(
            <div
              className="share__panel"
              role="dialog"
              aria-label={t('watch.share')}
              ref={panelRef}
              style={{ top: `${pos.top}px`, left: `${pos.left}px`, width: `${pos.width}px` }}
            >
              <div className="share__grid">
                {targets.map(target => (
                  <a
                    key={target.id}
                    className="share__item"
                    href={target.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={() => setOpen(false)}
                  >
                    <span className="share__ico">{target.icon}</span>
                    <span className="share__name">{target.label}</span>
                  </a>
                ))}
              </div>

              <div className="share__link">
                <Link2 size={13} className="share__link-ico" />
                <span className="share__url">{url.replace(/^https?:\/\//, '')}</span>
                <button type="button" className="share__copy" onClick={copy}>
                  {copied ? <Check size={13} /> : <Copy size={13} />}
                  {copied ? t('watch.copied') : t('watch.copyLink')}
                </button>
              </div>
            </div>,
            document.body
          )
        : null}
    </div>
  );
}
