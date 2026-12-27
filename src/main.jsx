import './lib/oldTv.js';
import { StrictMode, Suspense, lazy } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.jsx';
import './lite.css';
import { I18nProvider, i18nReady } from './i18n';
import { AuthProvider } from './lib/auth';
import { SettingsProvider } from './lib/settings';
import { TvModeProvider } from './lib/tvMode';
import { applyConsentSideEffects, readConsent } from './lib/cookies';
import { captureKeyFromHash } from './lib/e2ee';
import { loadAuthConfig } from './lib/authConfig';
import { installDevtoolsGuard } from './lib/devtoolsGuard';
import { installVisitGuard } from './lib/visitGuard';
import { installTvSignIn } from './lib/tvSignIn';

// El celular como control de una TV: página aparte, sin cargar el resto de la web.
const RemoteControl = lazy(() => import('./components/RemoteControl'));

Promise.all([window.kinoraOriginReady ?? true, i18nReady]).then(([allowed]) => {
  if (!allowed) return;
  if (/^\/control\/?$/.test(window.location.pathname)) {
    createRoot(document.getElementById('root')).render(
      <I18nProvider>
        <Suspense fallback={null}>
          <RemoteControl />
        </Suspense>
      </I18nProvider>
    );
    return;
  }
  captureKeyFromHash();
  installDevtoolsGuard();
  installVisitGuard();
  installTvSignIn();

  loadAuthConfig();

  const existing = readConsent();
  if (existing) applyConsentSideEffects(existing);

  createRoot(document.getElementById('root')).render(
    <StrictMode>
      <I18nProvider>
        <AuthProvider>
          <SettingsProvider>
            <TvModeProvider>
              <App />
            </TvModeProvider>
          </SettingsProvider>
        </AuthProvider>
      </I18nProvider>
    </StrictMode>
  );
});
