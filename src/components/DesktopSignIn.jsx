import { useState } from 'react';
import { LoginDialog } from './AccountButton';
import { useT } from '../i18n';
import { useAuth } from '../lib/auth';
import './DesktopSignIn.css';

const approvePath = '/api/auth/desktop/approve';

export default function DesktopSignIn() {
  const { user, signOut } = useAuth();
  const t = useT();
  const id = new URLSearchParams(window.location.search).get('request') || '';
  const [code, setCode] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (busy || !user) return;
    setBusy(true);
    setStatus('');
    try {
      const res = await fetch(approvePath, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store',
        body: JSON.stringify({ id, code })
      });
      const body = await res.json();
      setStatus(res.ok && body.ok ? 'complete' : body.error === 'invalid_code' ? 'invalid' :
        res.status === 410 ? 'expired' : res.status === 401 ? 'signInAgain' : 'unavailable');
    } catch {
      setStatus('unavailable');
    } finally {
      setBusy(false);
    }
  }

  const valid = /^[0-9a-f]{32}$/.test(id);
  return (
    <main className="desktop-link">
      <section className="auth__dialog" aria-labelledby="desktop-link-title">
        <img src="/assets/kinora-logo.svg" alt="" width="40" height="40" />
        <h1 id="desktop-link-title" className="auth__title">{t('auth.desktop.title')}</h1>
        {!valid || status === 'expired' ? (
          <p className="auth__text" role="status">{t('auth.desktop.expired')}</p>
        ) : status === 'complete' ? (
          <p className="auth__text" role="status">{t('auth.desktop.complete')}</p>
        ) : (
          <>
            <p className="auth__text" id="desktop-link-hint">{t('auth.desktop.hint')}</p>
            <div className="desktop-link__account">
              {user ? (
                <>
                  <span>{t('auth.desktop.account', { name: user.name })}</span>
                  <button type="button" className="btn btn--ghost" onClick={() => signOut()}>
                    {t('auth.desktop.changeAccount')}
                  </button>
                </>
              ) : (
                <button type="button" className="btn btn--play" onClick={() => setLoginOpen(true)}>{t('auth.login')}</button>
              )}
            </div>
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
          </>
        )}
      </section>
      <LoginDialog open={loginOpen} onClose={() => setLoginOpen(false)} />
    </main>
  );
}
