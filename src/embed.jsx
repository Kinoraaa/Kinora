import './lib/oldTv.js';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import EmbedApp from './components/EmbedApp';
import './lite.css';
import { I18nProvider, i18nReady, preloadLocale, resolveLocale } from './i18n';
import { TvModeProvider } from './lib/tvMode';
import { installVisitGuard } from './lib/visitGuard';

const rawIdioma = new URLSearchParams(window.location.search).get('idioma') || '';
const initialLocale = rawIdioma ? resolveLocale(rawIdioma) : null;

Promise.all([
  window.kinoraOriginReady ?? true,
  i18nReady,
  initialLocale ? preloadLocale(initialLocale) : null
]).then(([allowed]) => {
  if (!allowed) return;
  installVisitGuard();
  createRoot(document.getElementById('root')).render(
    <StrictMode>
      <I18nProvider initialLocale={initialLocale}>
        <TvModeProvider>
          <EmbedApp />
        </TvModeProvider>
      </I18nProvider>
    </StrictMode>
  );
});
