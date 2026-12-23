import './lib/oldTv.js';
import { createRoot } from 'react-dom/client';
import DesktopSignIn from './components/DesktopSignIn';
import { I18nProvider, i18nReady } from './i18n';
import { AuthProvider } from './lib/auth';
import { loadAuthConfig } from './lib/authConfig';
import './App.css';

loadAuthConfig();

i18nReady.then(() => createRoot(document.getElementById('root')).render(
  <I18nProvider>
    <AuthProvider>
      <DesktopSignIn />
    </AuthProvider>
  </I18nProvider>
));
