import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, Smartphone, X } from 'lucide-react';
import { useT } from '../i18n';
import { useTvMode } from '../lib/tvMode';
import { TV_REMOTE_OPEN, createTvLink, openTvRemote, pressOnTv } from '../lib/tvRemote';
import TvAppStatus from './TvAppStatus';
import './TvRemoteHost.css';

/** Botón de la barra: solo existe en un televisor. */
export function TvRemoteButton() {
  const t = useT();
  const { active } = useTvMode();
  if (!active) return null;
  return (
    <button type="button" className="topbar__icon" aria-label={t('remote.button')} title={t('remote.button')} aria-haspopup="dialog" onClick={openTvRemote}>
      <Smartphone size={18} aria-hidden="true" />
    </button>
  );
}

function QrCode({ text, label }) {
  const [code, setCode] = useState(null);
  useEffect(() => {
    let alive = true;
    setCode(null);
    if (text) {
      import('qrcode-generator').then(({ default: create }) => {
        const qr = create(0, 'M');
        qr.addData(text);
        qr.make();
        const size = qr.getModuleCount();
        let path = '';
        for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (qr.isDark(y, x)) path += `M${x} ${y}h1v1h-1z`;
        if (alive) setCode({ size, path });
      }).catch(() => {});
    }
    return () => { alive = false; };
  }, [text]);
  return (
    <div className="tv-link__qr" aria-busy={!code}>
      {code ? (
        <svg viewBox={`-3 -3 ${code.size + 6} ${code.size + 6}`} role="img" aria-label={label} shapeRendering="crispEdges">
          <path d={code.path} fill="#071233" />
        </svg>
      ) : null}
    </div>
  );
}

function LinkDialog({ title, qr, onClose, children, actions }) {
  const t = useT();
  const closeRef = useRef(null);
  useEffect(() => {
    const before = document.activeElement;
    closeRef.current?.focus();
    return () => before?.isConnected && before.focus({ preventScroll: true });
  }, []);
  return createPortal(
    <div className="tv-link" role="dialog" aria-modal="true" aria-labelledby="tv-link-title">
      <div className="tv-link__card">
        <QrCode text={qr} label={title} />
        <div className="tv-link__copy">
          <h2 id="tv-link-title">{title}</h2>
          {children}
          <div className="tv-link__actions">
            <button ref={closeRef} type="button" data-tv-close onClick={onClose}>
              <X size={16} aria-hidden="true" />
              {t('common.close')}
            </button>
            {actions}
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}

/** En modo TV: escucha al celular y enseña los QR para vincularlo o para iniciar sesión. */
export default function TvRemoteHost({ onHome, onSearch }) {
  const t = useT();
  const { active } = useTvMode();
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState('');
  const [phone, setPhone] = useState(false);
  const [signIn, setSignIn] = useState(null);
  const link = useRef(null);
  const actions = useRef(null);
  actions.current = { onHome, onSearch };

  useEffect(() => {
    if (!active) return undefined;
    const current = createTvLink({
      onPhone: setPhone,
      onKey(key, text) {
        if (key === 'home') actions.current.onHome();
        else if (key === 'text') actions.current.onSearch(text);
        else pressOnTv(key);
      }
    });
    link.current = current;
    const show = () => {
      setOpen(true);
      current.show().then(setUrl);
    };
    window.addEventListener(TV_REMOTE_OPEN, show);
    return () => {
      window.removeEventListener(TV_REMOTE_OPEN, show);
      current.stop();
      link.current = null;
      setOpen(false);
    };
  }, [active]);

  // La app de TV no puede abrir otro navegador: la cuenta se elige en el celular.
  useEffect(() => {
    const start = event => {
      event.detail.reply(true);
      setSignIn(event.detail);
    };
    const done = () => setSignIn(null);
    window.addEventListener('kinora:tv-signin', start);
    window.addEventListener('kinora:tv-signin-done', done);
    return () => {
      window.removeEventListener('kinora:tv-signin', start);
      window.removeEventListener('kinora:tv-signin-done', done);
    };
  }, []);

  const close = () => {
    setOpen(false);
    link.current?.hide();
  };

  // Al conectarse un celular nuevo ya no hace falta el QR.
  const wasPhone = useRef(phone);
  useEffect(() => {
    const arrived = phone && !wasPhone.current;
    wasPhone.current = phone;
    if (!arrived || !open) return undefined;
    const timer = setTimeout(close, 1800);
    return () => clearTimeout(timer);
  }, [phone, open]);

  if (signIn) {
    return (
      <LinkDialog title={t('remote.signInTitle')} onClose={() => {
          signIn.cancel();
          setSignIn(null);
        }}
        qr={`${window.location.origin}/auth/desktop.html?request=${signIn.request}`}>
        <p>{t('remote.signInText')}</p>
        <strong className="tv-link__code">{signIn.code}</strong>
      </LinkDialog>
    );
  }
  if (!open) return null;
  return (
    <LinkDialog title={t('remote.title')} qr={url} onClose={close}
      actions={phone ? (
        <button type="button" onClick={() => {
          link.current.unlink();
          link.current.show().then(setUrl);
        }}>
          {t('remote.unlink')}
        </button>
      ) : null}>
      <ol>
        <li>{t('remote.step1')}</li>
        <li>{t('remote.step2')}</li>
        <li>{t('remote.step3')}</li>
      </ol>
      <p className="tv-link__status" role="status" data-on={phone || undefined}>
        {phone ? <Check size={16} aria-hidden="true" /> : null}
        {phone ? t('remote.phoneOn') : t('remote.waiting')}
      </p>
      <TvAppStatus className="tv-link__device" />
    </LinkDialog>
  );
}
