import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { useAuth } from './auth';
import { useI18n } from '../i18n';
import { setCatalogSafe } from './catalogCache';

/**
 * Preferencias de la cuenta: apodo público, idioma de la interfaz, idioma de
 * reproducción y control parental. Viven en el servidor (junto a la sesión) y
 * se aplican al cargar; el invitado sigue usando solo el idioma local.
 */

export const DEFAULT_SETTINGS = {
  alias: '',
  username: '',
  ui_locale: '',
  audio_lang: '',
  parental: false,
};

const SettingsContext = createContext({
  settings: DEFAULT_SETTINGS,
  loading: false,
  save: async () => {},
});

const readAudioMirror = () => {
  try {
    return localStorage.getItem('kinora_dub_lang') || '';
  } catch {
    return '';
  }
};

export function SettingsProvider({ children }) {
  const { user } = useAuth();
  const { setLocale } = useI18n();
  const [settings, setSettings] = useState(() => ({ ...DEFAULT_SETTINGS, audio_lang: readAudioMirror() }));
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!user?.id) {
      setCatalogSafe(false);
      setSettings({ ...DEFAULT_SETTINGS, audio_lang: readAudioMirror() });
      return undefined;
    }
    let alive = true;
    setLoading(true);
    fetch('/api/settings', { cache: 'no-store', credentials: 'same-origin' })
      .then(response => (response.ok ? response.json() : null))
      .then(data => {
        if (!alive || !data?.ok || !data.settings) return;
        setCatalogSafe(data.settings.parental);
        setSettings(current => ({ ...current, ...data.settings }));
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [user?.id]);

  // El idioma guardado manda sobre la detección del navegador.
  useEffect(() => {
    if (settings.ui_locale) setLocale(settings.ui_locale);
  }, [settings.ui_locale, setLocale]);

  // El reproductor lee esta clave; mantenerla sincronizada evita que el
  // idioma de reproducción cambie al recargar.
  useEffect(() => {
    if (!settings.audio_lang) return;
    try {
      localStorage.setItem('kinora_dub_lang', settings.audio_lang);
    } catch {
      /* almacenamiento bloqueado */
    }
  }, [settings.audio_lang]);

  const save = useCallback(async patch => {
    const response = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
      cache: 'no-store',
      credentials: 'same-origin',
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok || !data?.ok || !data.settings) {
      const error = new Error(data?.error || 'save_failed');
      error.code = data?.error || 'save_failed';
      error.retryAt = data?.retry_at || 0;
      throw error;
    }
    setCatalogSafe(data.settings.parental);
    setSettings(current => ({ ...current, ...data.settings }));
    if (patch && ('alias' in patch || 'username' in patch)) {
      window.dispatchEvent(new Event('kinora:identity-changed'));
    }
    return data.settings;
  }, []);

  const value = useMemo(
    () => ({ settings, loading, save }),
    [settings, loading, save]
  );

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export const useSettings = () => useContext(SettingsContext);
