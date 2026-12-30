import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { isCrawler } from '../lib/crawler';

// Cada diccionario va en su propio archivo y solo se descarga el que se usa:
// los quince juntos eran ~550 kB de JavaScript en cada visita.
const LOADERS = {
  ar: () => import('./locales/ar'),
  de: () => import('./locales/de'),
  en: () => import('./locales/en'),
  es: () => import('./locales/es'),
  fr: () => import('./locales/fr'),
  hi: () => import('./locales/hi'),
  id: () => import('./locales/id'),
  it: () => import('./locales/it'),
  ja: () => import('./locales/ja'),
  ko: () => import('./locales/ko'),
  pt: () => import('./locales/pt'),
  ru: () => import('./locales/ru'),
  tr: () => import('./locales/tr'),
  vi: () => import('./locales/vi'),
  zh: () => import('./locales/zh')
};
// Traducidos por completo: no necesitan el inglés de respaldo.
// (tests/i18n.test.mjs avisa si a uno le falta una clave).
const COMPLETE = new Set(['en', 'es']);
const loaded = {};

export const LOCALE_CODES = Object.keys(LOADERS);
export const DEFAULT_LOCALE = 'en';

const RTL = new Set(['ar', 'he', 'fa', 'ur']);
const STORAGE_KEY = 'kinora_ui_locale';

const base = tag => String(tag || '').toLowerCase().replace('_', '-').split('-')[0];

/**
 * Normaliza un código de UI/stream (es-MX, pt-BR, en…) al locale de diccionario.
 */
export function resolveLocale(tags) {
  const list = (Array.isArray(tags) ? tags : [tags]).filter(Boolean);
  for (const raw of list) {
    const full = String(raw || '').toLowerCase().replace('_', '-');
    const b = base(full);
    if (LOADERS[b]) return b;
    if (LOADERS[full]) return full;
  }
  return DEFAULT_LOCALE;
}

function detect() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) return resolveLocale(saved);
  } catch {
    /* ignore */
  }
  if (typeof navigator === 'undefined') return DEFAULT_LOCALE;
  // Google navega en inglés: la dirección oficial de /peliculas/… pasaba a /movies/….
  if (isCrawler()) return 'es';
  const tags = navigator.languages?.length ? navigator.languages : [navigator.language];
  return resolveLocale(tags);
}

async function loadLocale(code) {
  const wanted = COMPLETE.has(code) ? [code] : [code, DEFAULT_LOCALE];
  await Promise.all(wanted.filter(key => !loaded[key]).map(async key => {
    loaded[key] = (await LOADERS[key]()).default;
  }));
}

/** El idioma inicial, ya descargado: hay que esperarlo antes de montar la app. */
export const i18nReady = loadLocale(detect()).catch(() => loadLocale(DEFAULT_LOCALE).catch(() => {}));

/** Descarga un idioma concreto antes de montar (p. ej. el embed que trae ?idioma=). */
export async function preloadLocale(code) {
  const resolved = resolveLocale(code);
  try {
    await loadLocale(resolved);
  } catch {
    /* queda el idioma detectado */
  }
  return resolved;
}

const read = (dictionary, path) =>
  path.split('.').reduce((node, key) => (node && typeof node === 'object' ? node[key] : undefined), dictionary);

const interpolate = (text, vars) => {
  if (!vars) return text;
  return Object.keys(vars).reduce((out, key) => out.split(`{${key}}`).join(String(vars[key])), text);
};

const I18nContext = createContext({
  locale: 'en',
  dir: 'ltr',
  t: key => key,
  setLocale: () => {}
});

export function I18nProvider({ children, initialLocale = null }) {
  const [locale, setLocaleState] = useState(() => (initialLocale ? resolveLocale(initialLocale) : detect()));
  const dir = RTL.has(locale) ? 'rtl' : 'ltr';

  const wantedRef = useRef(locale);

  const setLocale = useCallback(code => {
    const next = resolveLocale(code);
    wantedRef.current = next;
    // El texto cambia cuando llega el diccionario; si falla la red se queda el actual.
    loadLocale(next).then(() => {
      if (wantedRef.current === next) setLocaleState(next);
    }, () => {});
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = dir;
    document.documentElement.dataset.locale = locale;
  }, [locale, dir]);

  const value = useMemo(() => {
    const dictionary = loaded[locale] ?? loaded[DEFAULT_LOCALE];
    const t = (key, vars) => {
      const value = read(dictionary, key);
      if (typeof value === 'string') return interpolate(value, vars);
      const fallback = read(loaded[DEFAULT_LOCALE], key);
      return typeof fallback === 'string' ? interpolate(fallback, vars) : key;
    };
    return { locale, dir, t, setLocale };
  }, [locale, dir, setLocale]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export const useI18n = () => useContext(I18nContext);

export const useT = () => useContext(I18nContext).t;