import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, Loader2, X } from 'lucide-react';
import { LOCALE_CODES, useT } from '../i18n';
import { AUDIO_LANGS, streamLangFor } from '../lib/audioLangs';
import FilterSelect from './FilterSelect';
import TvAppStatus from './TvAppStatus';
import { useSettings } from '../lib/settings';
import { useTvMode } from '../lib/tvMode';
import './SettingsDialog.css';

const PAGE_NAMES = {
  es: 'Español',
  en: 'English',
  pt: 'Português',
  fr: 'Français',
  de: 'Deutsch',
  it: 'Italiano',
  ru: 'Русский',
  ja: '日本語',
  ko: '한국어',
  zh: '中文',
  ar: 'العربية',
  hi: 'हिन्दी',
  tr: 'Türkçe',
  id: 'Bahasa Indonesia',
  vi: 'Tiếng Việt'
};

const PAGE_LANGS = LOCALE_CODES.map(code => ({ code, name: PAGE_NAMES[code] || code.toUpperCase() }));

export default function SettingsDialog({ open, onClose }) {
  const t = useT();
  const { settings, save } = useSettings();
  const { active: tvMode, optimized, setOptimized } = useTvMode();
  const [draft, setDraft] = useState(settings);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const closeRef = useRef(null);
  // La copia viva evita reiniciar el formulario cada vez que el guardado
  // actualiza el contexto (eso borraba el aviso de "Guardado").
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  useEffect(() => {
    if (!open) return undefined;
    setDraft(settingsRef.current);
    setError('');
    setSaved(false);
    const timer = window.setTimeout(() => closeRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      if (event.key === 'Escape' && !saving) onClose();
    };
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = previous;
      window.removeEventListener('keydown', onKey);
    };
  }, [open, saving, onClose]);

  if (!open) return null;

  const whenText = ts => {
    try {
      return new Intl.DateTimeFormat(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' }).format(
        new Date(ts * 1000)
      );
    } catch {
      return '';
    }
  };
  const usernameLocked = Boolean(settings.username) && settings.username_left === 0;
  const usernameHint = !settings.username
    ? t('settings.usernameHint')
    : usernameLocked
      ? t('settings.usernameNoChanges')
      : settings.username_next
        ? t('settings.usernameWait', { when: whenText(settings.username_next), n: settings.username_left })
        : t('settings.usernameLeft', { n: settings.username_left ?? 3 });

  const messageFor = (code, retryAt) => {
    if (code === 'username_limit') return t('settings.errors.usernameLimit');
    if (code === 'username_cooldown') return t('settings.errors.usernameCooldown', { when: whenText(retryAt) });
    if (code === 'bad_alias') return t('settings.errors.alias');
    if (code === 'bad_username') return t('settings.errors.username');
    if (code === 'username_taken') return t('settings.errors.usernameTaken');
    if (code === 'username_forbidden' || code === 'alias_forbidden') return t('settings.errors.forbidden');
    if (code === 'auth_required') return t('settings.errors.session');
    return t('settings.errors.generic');
  };

  const submit = async event => {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setError('');
    setSaved(false);
    try {
      await save({
        alias: draft.alias,
        username: draft.username || '',
        ui_locale: draft.ui_locale,
        audio_lang: draft.audio_lang,
        parental: Boolean(draft.parental)
      });
      if (Boolean(draft.parental) !== Boolean(settings.parental)) {
        // El modo cristiano filtra listados ya cargados: recargar aplica el
        // ajuste a todo el catálogo en pantalla de una vez.
        window.location.reload();
        return;
      }
      setSaved(true);
    } catch (caught) {
      setError(messageFor(caught?.code, caught?.retryAt));
    } finally {
      setSaving(false);
    }
  };

  return createPortal(
    <div
      className="settings"
      onMouseDown={event => {
        if (event.target === event.currentTarget && !saving) onClose();
      }}
    >
      <form
        className="settings__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        onSubmit={submit}
      >
        <button
          ref={closeRef}
          type="button"
          className="settings__close"
          onClick={onClose}
          disabled={saving}
          aria-label={t('common.close')}
        >
          <X size={17} />
        </button>

        <h2 id="settings-title" className="settings__title">
          {t('settings.title')}
        </h2>
        <p className="settings__lead">{t('settings.lead')}</p>

        <label className="settings__field">
          <span className="settings__label">{t('settings.alias')}</span>
          <input
            type="text"
            value={draft.alias}
            maxLength={24}
            placeholder={t('settings.aliasPlaceholder')}
            onChange={event => setDraft(current => ({ ...current, alias: event.target.value }))}
            autoComplete="nickname"
          />
          <span className="settings__hint">{t('settings.aliasHint')}</span>
        </label>

        <label className="settings__field">
          <span className="settings__label">{t('settings.username')}</span>
          <span className="settings__handle">
            <i aria-hidden="true">@</i>
            <input
              type="text"
              value={draft.username || ''}
              maxLength={20}
              placeholder={t('settings.usernamePlaceholder')}
              onChange={event =>
                setDraft(current => ({
                  ...current,
                  username: event.target.value.toLowerCase().replace(/[^a-z0-9_.]/g, '')
                }))
              }
              autoComplete="username"
              spellCheck={false}
              readOnly={usernameLocked}
            />
          </span>
          <span className="settings__hint">{usernameHint}</span>
        </label>

        <div className="settings__field">
          <FilterSelect
            label={t('settings.pageLang')}
            value={draft.ui_locale}
            options={PAGE_LANGS.map(lang => ({ value: lang.code, label: lang.name }))}
            onChange={value => setDraft(current => ({ ...current, ui_locale: value }))}
            anyLabel={t('settings.auto')}
            portal
          />
          <span className="settings__hint">{t('settings.pageLangHint')}</span>
        </div>

        <div className="settings__field">
          <FilterSelect
            label={t('settings.audioLang')}
            value={streamLangFor(draft.audio_lang)}
            options={AUDIO_LANGS.map(lang => ({ value: lang.code, label: t(lang.labelKey) }))}
            onChange={value => setDraft(current => ({ ...current, audio_lang: value }))}
            anyLabel={t('settings.auto')}
            portal
          />
          <span className="settings__hint">{t('settings.audioLangHint')}</span>
        </div>

        <label className="settings__switch">
          <input
            type="checkbox"
            checked={Boolean(draft.parental)}
            onChange={event => setDraft(current => ({ ...current, parental: event.target.checked }))}
          />
          <span className="settings__switch-track" aria-hidden="true">
            <span />
          </span>
          <span className="settings__switch-copy">
            <strong>{t('settings.parental')}</strong>
            <em>{t('settings.parentalHint')}</em>
          </span>
        </label>

        {/* Preferencia del dispositivo (localStorage): se aplica al instante,
            sin pasar por «Guardar». */}
        <label className="settings__switch">
          <input
            type="checkbox"
            checked={tvMode || optimized}
            disabled={tvMode}
            onChange={event => setOptimized(event.target.checked)}
          />
          <span className="settings__switch-track" aria-hidden="true">
            <span />
          </span>
          <span className="settings__switch-copy">
            <strong>{t('settings.optimize')}</strong>
            <em>{tvMode ? t('settings.optimizeTv') : t('settings.optimizeHint')}</em>
          </span>
        </label>

        <TvAppStatus className="settings__hint" />

        {error ? (
          <p className="settings__error" role="alert">
            {error}
          </p>
        ) : null}

        <div className="settings__actions">
          {saved ? (
            <span className="settings__saved">
              <Check size={14} />
              {t('settings.saved')}
            </span>
          ) : null}
          <button type="button" className="settings__cancel" onClick={onClose} disabled={saving}>
            {t('settings.cancel')}
          </button>
          <button type="submit" className="settings__save" disabled={saving}>
            {saving ? <Loader2 size={15} className="spin" /> : null}
            {saving ? t('settings.saving') : t('settings.save')}
          </button>
        </div>
      </form>
    </div>,
    document.body
  );
}
