import { useEffect, useRef, useState } from 'react';
import { useT } from '../i18n';
import { loadTurnstile } from '../lib/playbackTurnstile';
import { maybeTvDevice } from '../lib/tvDevice';
import { useTvMode } from '../lib/tvMode';
import './SiteGate.css';

// Buscadores y vistas previas de enlaces no pasan por el captcha (SEO y OG).
const CRAWLER = /bot|crawler|spider|slurp|facebookexternalhit|whatsapp|telegram|discord|embedly|preview/i;

// Algunas TV se presentan como un PC con Linux o una tableta: si la verificación no
// avanza en este tiempo, o falla, se les ofrece entrar en modo TV.
const TV_EXIT_MS = 10_000;

async function postToken(token) {
  const response = await fetch('/api/site/verify', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data?.ok) throw new Error(data?.error || 'site_turnstile_failed');
}

/**
 * Verificación de Cloudflare Turnstile una sola vez al entrar al sitio.
 * El servidor deja una cookie firmada y el reproductor ya no la vuelve a pedir.
 */
export default function SiteGate() {
  const t = useT();
  const { active: tvMode, toggle: toggleTvMode } = useTvMode();
  const [tvExit, setTvExit] = useState(false);
  const [gate, setGate] = useState(null); // {sitekey, action} mientras haga falta
  const [status, setStatus] = useState('idle'); // idle | checking | error
  const widgetRef = useRef(null);
  const idRef = useRef(undefined);

  useEffect(() => {
    if (tvMode) {
      setGate(null);
      return undefined;
    }
    if (CRAWLER.test(navigator.userAgent || '')) return undefined;
    let cancelled = false;
    fetch('/api/site/gate', { credentials: 'same-origin', cache: 'no-store' })
      .then(response => (response.ok ? response.json() : null))
      .then(data => {
        if (!cancelled && data?.required && data.sitekey) setGate({ sitekey: data.sitekey, action: data.action || 'site' });
      })
      .catch(() => {
        /* sin red: el reproductor conserva su propia verificación de respaldo */
      });
    return () => {
      cancelled = true;
    };
  }, [tvMode]);

  useEffect(() => {
    if (!gate || !maybeTvDevice()) return undefined;
    if (status === 'error') {
      setTvExit(true);
      return undefined;
    }
    const timer = window.setTimeout(() => setTvExit(true), TV_EXIT_MS);
    return () => window.clearTimeout(timer);
  }, [gate, status]);

  useEffect(() => {
    if (!gate) return undefined;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    let turnstile;
    let disposed = false;
    loadTurnstile()
      .then(api => {
        if (disposed || !widgetRef.current) return;
        turnstile = api;
        idRef.current = api.render(widgetRef.current, {
          sitekey: gate.sitekey,
          action: gate.action,
          theme: 'dark',
          language: 'auto',
          size: window.innerWidth < 370 ? 'compact' : 'flexible',
          callback: async token => {
            setStatus('checking');
            try {
              await postToken(token);
              if (!disposed) setGate(null);
            } catch {
              if (!disposed) setStatus('error');
            }
          },
          'error-callback': code => {
            // 1xxxxx = clave o dominio mal configurados: no bloquear el sitio por eso.
            if (/^1\d{5}$/.test(String(code || ''))) setGate(null);
            else setStatus('error');
            return true;
          },
          'expired-callback': () => api.reset(idRef.current),
        });
      })
      .catch(() => {
        // Si el script de Cloudflare no carga, se deja pasar: el reproductor
        // sigue teniendo su verificación de respaldo.
        if (!disposed) setGate(null);
      });
    return () => {
      disposed = true;
      document.body.style.overflow = previous;
      if (turnstile && idRef.current !== undefined) turnstile.remove(idRef.current);
      idRef.current = undefined;
    };
  }, [gate]);

  if (!gate) return null;

  const retry = () => {
    setStatus('idle');
    if (window.turnstile && idRef.current !== undefined) window.turnstile.reset(idRef.current);
  };

  return (
    <div className="site-gate" role="dialog" aria-modal="true" aria-labelledby="site-gate-title">
      <div className="site-gate__card">
        <strong className="site-gate__brand">Kinora</strong>
        <h1 id="site-gate-title">{t('siteGate.title')}</h1>
        <p>{t('siteGate.body')}</p>
        <div className="site-gate__widget" ref={widgetRef} />
        {status === 'checking' ? <p className="site-gate__status">{t('siteGate.checking')}</p> : null}
        {status === 'error' ? (
          <div className="site-gate__error">
            <p>{t('siteGate.error')}</p>
            <button type="button" onClick={retry}>{t('siteGate.retry')}</button>
          </div>
        ) : null}
        {tvExit && status !== 'checking' ? (
          <button type="button" className="site-gate__tv" autoFocus onClick={toggleTvMode}>{t('siteGate.tv')}</button>
        ) : null}
      </div>
    </div>
  );
}
