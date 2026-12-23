import './lib/oldTv.js';
import { StrictMode } from 'react';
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

Promise.all([window.kinoraOriginReady ?? true, i18nReady]).then(([allowed]) => {
  if (!allowed) return;
  captureKeyFromHash();
  installDevtoolsGuard();
  installVisitGuard();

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
