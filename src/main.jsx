import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.jsx';
import { I18nProvider } from './i18n';
import { AuthProvider } from './lib/auth';
import { SettingsProvider } from './lib/settings';
import { TvModeProvider } from './lib/tvMode';
import { applyConsentSideEffects, readConsent } from './lib/cookies';
import { captureKeyFromHash } from './lib/e2ee';
import { loadAuthConfig } from './lib/authConfig';
import { installDevtoolsGuard } from './lib/devtoolsGuard';
import { installVisitGuard } from './lib/visitGuard';

Promise.resolve(window.kinoraOriginReady ?? true).then(allowed => {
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
