import { useEffect, useRef, useState } from 'react';
import { LoginDialog } from './AccountButton';
import { useT } from '../i18n';
import { preloadGoogleIdentity, useAuth } from '../lib/auth';
import './DesktopSignIn.css';

const approvePath = '/api/auth/desktop/approve';
// La app de celular que abrió esta página. El nombre del paquete va en el enlace de regreso
// para que ninguna otra app instalada pueda recibirlo.
const APPS = new Map([['movil', 'co.com.kinora.movil'], ['prueba', 'co.com.kinora.movil.prueba']]);
const PROVIDERS = { google: 'Google', discord: 'Discord' };

async function approve(body) {
  try {
    const res = await fetch(approvePath, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      cache: 'no-store',
      body: JSON.stringify(body)
    });
    const data = await res.json();
    if (res.ok && data.ok) return { status: 'complete', grant: data.grant };
    return {
      status: data.error === 'invalid_code' ? 'invalid' :
        res.status === 410 ? 'expired' : res.status === 401 ? 'signInAgain' : 'unavailable'
    };
  } catch {
    return { status: 'unavailable' };
  }
}

export default function DesktopSignIn() {
  const t = useT();
  const params = new URLSearchParams(window.location.search);
  const id = params.get('request') || '';
  const app = APPS.get(params.get('app')) || '';
  const valid = /^[0-9a-f]{32}$/.test(id);
  return (
    <main className="desktop-link">
      <section className="auth__dialog" aria-labelledby="desktop-link-title">
        <img src="/assets/kinora-logo.svg" alt="" width="40" height="40" />
        <h1 id="desktop-link-title" className="auth__title">{t(app ? 'auth.desktop.app.title' : 'auth.desktop.title')}</h1>
        {!valid ? <p className="auth__text" role="status">{t('auth.desktop.expired')}</p>
          : app ? <PhoneApp id={id} app={app} preferred={params.get('con')} /> : <WithCode id={id} />}
      </section>
    </main>
  );
}

function Account({ onLogin }) {
  const { user, signOut } = useAuth();
  const t = useT();
  return (
    <div className="desktop-link__account">
      {user ? (
        <>
          <span>{t('auth.desktop.account', { name: user.name })}</span>
          <button type="button" className="btn btn--ghost" onClick={() => signOut()}>{t('auth.desktop.changeAccount')}</button>
        </>
      ) : <button type="button" className="btn btn--play" onClick={onLogin}>{t('auth.login')}</button>}
    </div>
  );
}

/** La app está en este mismo celular: se elige la cuenta y el regreso la deja abierta allá. */
function PhoneApp({ id, app, preferred }) {
  const { user, busy, signInWithGoogle, signInWithDiscord } = useAuth();
  const t = useT();
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [back, setBack] = useState('');
  const working = useRef(false);
  const first = preferred === 'discord' ? 'discord' : 'google';
  const other = first === 'google' ? 'discord' : 'google';

  useEffect(() => { void preloadGoogleIdentity(); }, []);

  const enter = async () => {
    if (working.current) return;
    working.current = true;
    const answer = await approve({ id, app: true });
    working.current = false;
    if (answer.grant) {
      const link = `intent://entrar?${new URLSearchParams({ id, pase: answer.grant })}#Intent;scheme=kinora-movil;package=${app};end`;
      setBack(link);
      window.location.href = link;
    }
    setStatus(answer.status);
  };
  const choose = async provider => {
    setError('');
    try {
      if (await (provider === 'google' ? signInWithGoogle() : signInWithDiscord())) await enter();
    } catch (caught) {
      setError(caught?.code === 'missing_config' ? t('auth.errors.config', { provider: PROVIDERS[provider] })
        : t(`auth.errors.${caught?.code === 'popup_blocked' ? 'popup' : caught?.code === 'cancelled' ? 'cancelled' : 'generic'}`));
    }
  };

  if (status === 'expired') return <p className="auth__text" role="status">{t('auth.desktop.expired')}</p>;
  if (back) {
    return (
      <>
        <p className="auth__text" role="status">{t('auth.desktop.app.complete')}</p>
        <a className="btn btn--play desktop-link__wide" href={back}>{t('auth.desktop.app.back')}</a>
      </>
    );
  }
  return (
    <>
      <p className="auth__text">{t('auth.desktop.app.hint')}</p>
      {user ? (
        <>
          <Account />
          <button type="button" className="btn btn--play desktop-link__wide" onClick={enter}>{t('auth.desktop.app.enter')}</button>
        </>
      ) : (
        <div className="desktop-link__form">
          <button type="button" className="btn btn--play desktop-link__wide" disabled={Boolean(busy)} onClick={() => choose(first)}>
            {busy === first ? t('auth.connecting') : t(first === 'google' ? 'auth.continueGoogle' : 'auth.continueDiscord')}
          </button>
          <button type="button" className="btn btn--ghost desktop-link__wide" disabled={Boolean(busy)} onClick={() => choose(other)}>
            {t('auth.desktop.app.other', { provider: PROVIDERS[other] })}
          </button>
        </div>
      )}
      {(error || status) && <p className="auth__error" role="alert">{error || t(`auth.desktop.${status}`)}</p>}
    </>
  );
}

/** Apps de PC y TV, o un celular distinto: se confirma con el código que enseña la app. */
function WithCode({ id }) {
  const { user } = useAuth();
  const t = useT();
  const [code, setCode] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (busy || !user) return;
    setBusy(true);
    setStatus('');
    setStatus((await approve({ id, code })).status);
    setBusy(false);
  }

  if (status === 'expired' || status === 'complete') {
    return <p className="auth__text" role="status">{t(`auth.desktop.${status}`)}</p>;
  }
  return (
    <>
      <p className="auth__text" id="desktop-link-hint">{t('auth.desktop.hint')}</p>
      <Account onLogin={() => setLoginOpen(true)} />
      {user && (
        <form className="desktop-link__form" method="post" action={approvePath} onSubmit={submit}>
          <label htmlFor="desktop-link-code">{t('auth.desktop.code')}</label>
          <input id="desktop-link-code" type="text" name="code" inputMode="numeric" autoComplete="one-time-code"
            pattern="[0-9]{6}" maxLength={6} required value={code} aria-invalid={status === 'invalid'}
            aria-describedby="desktop-link-hint"
            onChange={event => { setCode(event.target.value); setStatus(''); }} />
          <button className="btn btn--play" type="submit" disabled={busy}>{t('auth.desktop.confirm')}</button>
        </form>
      )}
      {status && <p className="auth__error" role="alert">{t(`auth.desktop.${status}`)}</p>}
      <LoginDialog open={loginOpen} onClose={() => setLoginOpen(false)} />
    </>
  );
}
