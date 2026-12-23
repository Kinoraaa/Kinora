import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Calendar,
  Camera,
  ChevronRight,
  Eraser,
  Eye,
  Film,
  Flower2,
  Heart,
  ImagePlus,
  Lock,
  Loader2,
  MessageCircle,
  Move,
  Palette,
  Pause,
  Pencil,
  Play,
  RotateCcw,
  Tv,
  User,
  Users,
  X
} from 'lucide-react';
import { openFriends } from '../lib/social';
import FriendButton from './FriendButton';
import { useI18n, useT } from '../i18n';
import { useAuth } from '../lib/auth';
import { requestAchievementCheck } from '../lib/achievements';
import { api } from '../lib/media';
import { useRelativeTime } from '../lib/relativeTime';
import { tmdbSize } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import { bloomPalettes, DEFAULT_BLOOM_PALETTE } from '../lib/profile-effects/bloom/palettes';
import { DEFAULT_HOLOGRAPHIC_FINISH, holographicFinishes } from '../lib/profile-effects/holographic/presets';
import { DEFAULT_THERMAL_PALETTE, thermalPalettes } from '../lib/profile-effects/thermal/palettes';
import {
  BADGES,
  BIO_FONTS,
  NAME_FONTS,
  bioStyle,
  cardIsLight,
  fetchProfile,
  nameClass,
  nameStyle,
  saveProfile,
  shrinkImage
} from '../lib/profile';
import AchievementMedals from './AchievementMedals';
import GifPicker, { GifImage, gifUrl } from './GifPicker';
import MiniMarkdown from './MiniMarkdown';
import ProfileBloom from './ProfileBloom';
import ProfileDecrypt, { DECRYPT_GREEN } from './ProfileDecrypt';
import ProfileFlame from './ProfileFlame';
import ProfileHolographic from './ProfileHolographic';
import ProfileHorizon from './ProfileHorizon';
import ProfileThermal from './ProfileThermal';
import ProfileWaves, { WAVE_PALETTES } from './ProfileWaves';
import RichText from './RichText';
import './ProfilePanel.css';

export const ACCENTS = {
  azul: ['#2f6bff', '#0b1f5c'],
  aurora: ['#25c7a8', '#3a3fd8'],
  atardecer: ['#ff8a4c', '#a8327d'],
  bosque: ['#2f9e5b', '#123b2c'],
  noche: ['#5b4bd6', '#0a0f2e'],
  oro: ['#e6b84a', '#7a4a12'],
  rosa: ['#ff6fa8', '#5a1d6e'],
  carbon: ['#5c6474', '#111318']
};

const HEX_PAIR = /^#[0-9a-f]{6},#[0-9a-f]{6}$/;
const NAME_BADGE_COLORS = {
  pioneer: ['#ffd56b', '#ff9f43'],
  veteran: ['#6ef2c5', '#2fb6ff'],
  mythic: ['#d7a8ff', '#ff7eb6']
};

/** Colores del degradado: preset por nombre o par «#rrggbb,#rrggbb». */
export const accentColors = accent =>
  HEX_PAIR.test(accent || '') ? accent.split(',') : ACCENTS[accent] || ACCENTS.azul;

function whiteWeight(color) {
  if (!color) return 0;
  const channels = color.slice(1).match(/../g).map(channel => Number.parseInt(channel, 16));
  const lightness = Math.min(...channels) / 255;
  const nearWhite = Math.max(0, (lightness - 0.65) / 0.35);
  return nearWhite ** 2 * (3 - 2 * nearWhite);
}

const asPercent = value => `${(value * 100).toFixed(2)}%`;

function profileTheme(profile) {
  const [a, b] = accentColors(profile?.accent);
  const aWeight = whiteWeight(a);
  const bWeight = whiteWeight(b);
  const paper = Math.min(aWeight, bWeight);
  const card = profile?.card;
  const cardWeight = card ? whiteWeight(card) : paper;
  return {
    light: paper >= 0.7,
    style: {
      '--pf-a': a,
      '--pf-b': b,
      '--pf-paper': asPercent(paper),
      '--pf-a-mix': asPercent(0.52 + 0.48 * aWeight),
      '--pf-b-mix': asPercent(0.62 + 0.38 * bWeight),
      '--pf-card': card || undefined,
      '--pf-card-opacity': asPercent(0.82 + 0.18 * cardWeight),
      '--pf-card-white': asPercent(cardWeight)
    }
  };
}

const nameColors = (color, badge, card) => {
  if (HEX_PAIR.test(color)) return color.split(',');
  if (color) return [color, color];
  const base = cardIsLight(card) ? '#1d160a' : '#eaf2ff';
  return NAME_BADGE_COLORS[badge] || [base, base];
};

const DEFAULT_FRAME = { x: 50, y: 50, z: 1 };
const framePatch = (position, gif) =>
  gif ? { banner_gif: { ...gif, ...position } } : { banner_frame: position };

function Banner({ profile, onFrame = null }) {
  const [a, b] = accentColors(profile?.accent);
  const src = gifUrl(profile.banner_gif?.id, 'giphy') || profile.banner;
  const position = profile.banner_gif || profile.banner_frame || DEFAULT_FRAME;
  const frame = useRef(null);
  const drag = useRef(null);
  const framing = Boolean(src && onFrame);
  const anchor = `${position.x}% ${position.y}%`;
  const onDown = event => {
    if (!framing || event.button !== 0 || !event.isPrimary) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    drag.current = { x: event.clientX, y: event.clientY, startX: position.x, startY: position.y };
  };
  const onMove = event => {
    if (!drag.current || !frame.current) return;
    const box = frame.current.getBoundingClientRect();
    const k = 100 / position.z;
    const clamp = v => Math.round(Math.min(100, Math.max(0, v)) * 10) / 10;
    onFrame({
      z: position.z,
      x: clamp(drag.current.startX - ((event.clientX - drag.current.x) / box.width) * k),
      y: clamp(drag.current.startY - ((event.clientY - drag.current.y) / box.height) * k)
    });
  };
  const onUp = () => {
    drag.current = null;
  };
  return (
    <div
      ref={frame}
      className={framing ? 'profile__banner profile__banner--framing' : 'profile__banner'}
      style={{ backgroundImage: `linear-gradient(135deg, ${a}, ${b})` }}
      onPointerDown={framing ? onDown : undefined}
      onPointerMove={framing ? onMove : undefined}
      onPointerUp={framing ? onUp : undefined}
      onPointerCancel={framing ? onUp : undefined}
    >
      {src ? (
        <img
          className="profile__banner-image"
          src={src}
          alt=""
          draggable={false}
          referrerPolicy="no-referrer"
          style={{ objectPosition: anchor, transformOrigin: anchor, transform: `scale(${position.z})` }}
        />
      ) : null}
    </div>
  );
}

function TitleLink({ titleKey, onOpen }) {
  const [name, setName] = useState('');
  const match = /^(movie|tv):(\d+)(?::(\d+):(\d+))?$/.exec(titleKey || '');
  useEffect(() => {
    if (!match) return undefined;
    let alive = true;
    api('/api/detail', { id: match[2], media: match[1] })
      .then(data => alive && setName(data?.title || data?.name || ''))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [titleKey]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!match) return null;
  const episode = match[3] ? ` · T${match[3]} E${match[4]}` : '';
  return (
    <button
      type="button"
      className="profile__titlelink"
      onClick={() =>
        onOpen({
          id: Number(match[2]),
          media: match[1],
          kind: match[1],
          title: name
        })
      }
    >
      {(name || '…') + episode}
    </button>
  );
}

function PosterButton({ item, onOpen, reorderHint }) {
  return (
    <button
      type="button"
      title={item.title}
      aria-describedby={reorderHint}
      onClick={() =>
        onOpen?.({
          id: item.id,
          media: item.media,
          kind: item.media,
          title: item.title,
          poster: item.poster
        })
      }
    >
      {item.poster ? <img src={tmdbSize(item.poster, 'w342')} alt={item.title} loading="lazy" decoding="async" draggable={false} /> : <span>{item.title}</span>}
      {item.poster && item.title ? <span className="profile__poster-title">{item.title}</span> : null}
    </button>
  );
}

const RING_SWATCHES = ['#ffd166', '#ff8c42', '#ff4d6d', '#ff6fd8', '#9b5cff', '#2fb6ff', '#25c7a8', '#ffffff'];

/** Anillo de la foto: color sólido o degradado «#a,#b» (vacío = color del perfil). */
const ringStyle = ring => {
  if (!ring) return undefined;
  const [a, b] = ring.includes(',') ? ring.split(',') : [ring, ring];
  return { '--pf-ring': `linear-gradient(135deg, ${a}, ${b})`, '--pf-ring-glow': a };
};

const CARD_SWATCHES = ['#0b0b12', '#1d1533', '#0e2b2b', '#3a1020', '#ffd166', '#ff8c42', '#f5e6c8', '#ffffff'];

const cardClass = (card, extra, lightProfile, lightOverride) =>
  `profile__card${card ? ' profile__card--custom' : ''}${(lightOverride ?? (card ? cardIsLight(card) : lightProfile)) ? ' is-light' : ''}${extra ? ` ${extra}` : ''}`;

function HistoryList({ items, onOpen, onHide, hiding }) {
  const t = useT();
  const relative = useRelativeTime();
  return (
    <ol className={`profile__history${onHide ? ' profile__history--mine' : ''}`}>
      {items.map(item => {
        const Icon = item.media === 'tv' ? Tv : Film;
        return (
          <li key={`${item.media}:${item.id}`}>
            <button
              type="button"
              className="profile__history-entry"
              onClick={() =>
                onOpen({ id: item.id, media: item.media, kind: item.media, title: item.title, poster: item.poster })
              }
            >
              <span className="profile__history-thumb">
                {item.poster ? <img src={tmdbSize(item.poster, 'w154')} alt="" loading="lazy" decoding="async" /> : <Icon size={16} />}
              </span>
              <span className="profile__history-text">
                <strong>{item.title || '…'}</strong>
                <em>
                  <Icon size={11} />
                  {item.media === 'tv' ? t('profile.series') : t('profile.movie')}
                  {item.at ? <> · {relative(item.at)}</> : null}
                </em>
              </span>
            </button>
            {onHide ? (
              <button
                type="button"
                className="profile__history-hide"
                title={t('profile.hideWatched', { title: item.title })}
                aria-label={t('profile.hideWatched', { title: item.title })}
                disabled={hiding}
                onClick={() => onHide(item)}
              >
                <X size={15} aria-hidden="true" />
              </button>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

function EditorSection({ title, icon: Icon, initiallyOpen = false, children }) {
  return (
    <details className="profile__editor-section" open={initiallyOpen || undefined}>
      <summary>
        <Icon size={16} aria-hidden="true" />
        {title}
        <ChevronRight size={15} className="profile__editor-arrow" aria-hidden="true" />
      </summary>
      <div className="profile__editor-controls">{children}</div>
    </details>
  );
}

function ColorInput({ value, label, onChange }) {
  const apply = event => onChange(event.currentTarget.value.toLowerCase());
  // El evento input actualiza la vista mientras el selector sigue abierto.
  return <input type="color" aria-label={label} value={value} onInput={apply} onChange={apply} />;
}

function GradientPicker({ colors: [start, end], startLabel, endLabel, active, onChange }) {
  return (
    <div className={`profile__custom profile__gradient${active ? ' is-on' : ''}`}>
      <ColorInput label={startLabel} value={start} onChange={color => onChange(`${color},${end}`)} />
      <i aria-hidden="true" style={{ background: `linear-gradient(90deg, ${start}, ${end})` }} />
      <ColorInput label={endLabel} value={end} onChange={color => onChange(`${start},${color}`)} />
    </div>
  );
}

function FontSelect({ name, label, fonts, previewFont, value, onChange }) {
  const t = useT();
  const loadFont = () => previewFont(Object.keys(fonts)[0]);
  return (
    <label className="profile__label profile__editor-select">
      {label}
      <select
        name={name}
        className="profile__font-select"
        style={{ fontFamily: fonts[value]?.family }}
        value={value}
        onFocus={loadFont}
        onPointerDown={loadFont}
        onChange={event => onChange(event.target.value)}
      >
        <option value="" style={{ fontFamily: 'system-ui' }}>{t('profile.fontDefault')}</option>
        {Object.entries(fonts).map(([id, font]) => (
          <option key={id} value={id} style={{ fontFamily: font.family }}>{font.label}</option>
        ))}
      </select>
    </label>
  );
}

const EFFECT_OPTIONS = [
  ['flame-wrap', 'flameWrap'],
  ['waves', 'waves'],
  ['decrypt', 'decrypt'],
  ['bloom', 'bloom'],
  ['thermal', 'thermal'],
  ['holographic', 'holographic'],
  ['horizon', 'horizon']
];

function Editor({ profile, draft, updateDraft, canUseEffects, allowedEffects = [], onReplayWaves, onDone, onCancel }) {
  const t = useT();
  const { bio, accent, font, bio_font: bioFont, card, ring, profile_effect: effect, banner_gif: bannerGif, privacy } = draft;
  const backgroundPalettes = effect === 'holographic' ? holographicFinishes
    : effect === 'bloom' ? bloomPalettes
    : effect === 'thermal' ? thermalPalettes : null;
  const paletteField = effect === 'holographic' ? 'holographic_finish' : `${effect}_palette`;
  const canUseHologram = BADGES.includes(profile.badge);
  const [gifTarget, setGifTarget] = useState(null);
  const [saving, setSaving] = useState(false);
  const [preparingImage, setPreparingImage] = useState(false);
  const [error, setError] = useState('');
  const formRef = useRef(null);
  const headingRef = useRef(null);
  const avatarInput = useRef(null);
  const bannerInput = useRef(null);
  const hasBanner = Boolean((draft.banner ?? profile.banner) || bannerGif);
  const position = bannerGif || draft.banner_frame;

  useEffect(() => {
    headingRef.current?.focus({ preventScroll: true });
  }, []);

  const pick = async (event, kind) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setPreparingImage(true);
    setError('');
    try {
      const data = await shrinkImage(file, kind);
      if (formRef.current) {
        updateDraft(kind === 'banner'
          ? { banner: data, banner_gif: null, banner_frame: DEFAULT_FRAME }
          : { avatar: data, avatar_gif: undefined });
      }
    } catch (err) {
      console.warn('[perfil] no se pudo preparar la imagen:', err);
      setError(t(err.message === 'gif_giphy_only' ? 'profile.errors.gif_giphy_only' : 'profile.errors.bad_image'));
    } finally {
      setPreparingImage(false);
    }
  };

  const submit = async event => {
    event.preventDefault();
    if (saving || preparingImage) return;
    setSaving(true);
    setError('');
    const { font, card, ring, favorites, banner_gif, ...fields } = draft;
    const patch = {
      ...fields,
      name_font: font,
      card_color: card,
      ring_color: ring,
      banner_gif: banner_gif || ''
    };
    if (favorites !== profile.favorites) patch.favorites = favorites;
    try {
      const saved = await saveProfile(patch);
      if (formRef.current) onDone(saved);
    } catch (err) {
      const key = `profile.errors.${err.message}`;
      const text = t(key);
      setError(text === key ? t('profile.errors.generic') : text);
      setSaving(false);
    }
  };

  return (
    <form id="profile-editor" ref={formRef} className="profile__editor" onSubmit={submit} aria-labelledby="profile-editor-title">
      <header className="profile__editor-head">
        <span className="profile__editor-icon"><Pencil size={19} aria-hidden="true" /></span>
        <div>
          <h2 id="profile-editor-title" ref={headingRef} tabIndex={-1}>{t('profile.edit')}</h2>
          <p>{t('profile.livePreview')}</p>
        </div>
        <button type="button" className="profile__editor-close" onClick={onCancel} disabled={saving} aria-label={t('settings.cancel')}>
          <X size={17} />
        </button>
      </header>
      <div className="profile__editor-scroll" tabIndex={0} aria-label={t('profile.edit')}>
        <fieldset className="profile__editor-body" disabled={saving || preparingImage}>
          <EditorSection title={t('profile.appearance')} icon={Palette} initiallyOpen>
            <span className="profile__label">{t('profile.color')}</span>
            <div className="profile__accents">
              {Object.entries(ACCENTS).map(([id, [a, b]]) => (
                <button
                  key={id}
                  type="button"
                  aria-label={id}
                  aria-pressed={accent === id}
                  style={{ background: `linear-gradient(135deg, ${a}, ${b})` }}
                  onClick={() => updateDraft({ accent: id })}
                />
              ))}
            </div>
            <GradientPicker
              colors={accentColors(accent)}
              startLabel={t('profile.gradientStart')}
              endLabel={t('profile.gradientEnd')}
              active={HEX_PAIR.test(accent)}
              onChange={accent => updateDraft({ accent })}
            />

            <span className="profile__label">{t('profile.cardColor')}</span>
            <div className="profile__accents profile__accents--cards">
              <button
                type="button"
                className="profile__swatch-auto"
                aria-label={t('profile.cardAuto')}
                title={t('profile.cardAuto')}
                aria-pressed={!card}
                onClick={() => updateDraft({ card: '' })}
              >
                A
              </button>
              {CARD_SWATCHES.map(hex => (
                <button
                  key={hex}
                  type="button"
                  aria-label={hex}
                  aria-pressed={card === hex}
                  style={{ background: hex }}
                  onClick={() => updateDraft({ card: hex })}
                />
              ))}
            </div>
            <div className={`profile__custom${card && !CARD_SWATCHES.includes(card) ? ' is-on' : ''}`}>
              <span>{t('profile.cardCustom')}</span>
              <ColorInput
                label={t('profile.cardCustom')}
                value={card || '#1d1533'}
                onChange={card => updateDraft({ card })}
              />
            </div>

            <span className="profile__label">{t('profile.ringColor')}</span>
            <div className="profile__accents profile__accents--cards">
              <button
                type="button"
                className="profile__swatch-auto"
                aria-label={t('profile.ringAuto')}
                title={t('profile.ringAuto')}
                aria-pressed={!ring}
                onClick={() => updateDraft({ ring: '' })}
              >
                A
              </button>
              {RING_SWATCHES.map(hex => (
                <button
                  key={hex}
                  type="button"
                  className="profile__swatch-ring"
                  aria-label={hex}
                  aria-pressed={ring === hex}
                  style={{ '--swatch': hex }}
                  onClick={() => updateDraft({ ring: hex })}
                />
              ))}
            </div>
            <GradientPicker
              colors={ring ? (ring.includes(',') ? ring.split(',') : [ring, ring]) : ['#ffd166', '#9b5cff']}
              startLabel={t('profile.gradientStart')}
              endLabel={t('profile.gradientEnd')}
              active={HEX_PAIR.test(ring)}
              onChange={ring => updateDraft({ ring })}
            />

            {canUseHologram || canUseEffects ? (
              <label className="profile__label profile__editor-select">
                {t('profile.cardEffect')}
                <select name="profile_effect" value={effect} onChange={event => updateDraft({ profile_effect: event.target.value })}>
                  {canUseHologram ? <option value="hologram">{t('profile.hologram')}</option> : null}
                  {canUseEffects
                    ? EFFECT_OPTIONS.filter(([id]) => allowedEffects.includes(id)).map(([id, label]) => (
                        <option key={id} value={id}>{t(`profile.${label}`)}</option>
                      ))
                    : null}
                  <option value="none">{t('profile.noEffect')}</option>
                </select>
              </label>
            ) : null}
            {canUseEffects && effect === 'flame-wrap' ? (
              <div className="profile__custom profile__flame-color">
                <span>{t('profile.flameColor')}</span>
                <ColorInput
                  label={t('profile.flameColor')}
                  value={draft.flame_color || accentColors(accent)[0]}
                  onChange={flame_color => updateDraft({ flame_color })}
                />
                {draft.flame_color ? (
                  <button
                    type="button"
                    className="profile__name-reset"
                    aria-label={t('profile.resetFlameColor')}
                    title={t('profile.resetFlameColor')}
                    onClick={() => updateDraft({ flame_color: '' })}
                  >
                    <RotateCcw size={14} aria-hidden="true" />
                  </button>
                ) : null}
              </div>
            ) : null}
            {canUseEffects && effect === 'waves' ? (
              <>
                <fieldset className="profile__effect-palettes">
                  <legend className="profile__label">{t('profile.wavePalette')}</legend>
                  {WAVE_PALETTES.map(palette => (
                    <label key={palette} className="profile__effect-palette profile__wave-option" data-palette={palette}>
                      <input
                        type="radio"
                        name="wave_palette"
                        value={palette}
                        checked={draft.wave_palette === palette}
                        onChange={() => updateDraft({ wave_palette: palette })}
                      />
                      {t(`profile.wavePalettes.${palette}`)}
                    </label>
                  ))}
                </fieldset>
                <button type="button" className="profile__link profile__effect-action profile__wave-replay" onClick={onReplayWaves}>
                  <RotateCcw size={14} aria-hidden="true" /> {t('profile.replayWaves')}
                </button>
              </>
            ) : null}
            {canUseEffects && backgroundPalettes ? (
              <fieldset className="profile__effect-palettes">
                <legend className="profile__label">{t(`profile.${effect}Palette`)}</legend>
                {backgroundPalettes.map(({ id, colors, swatch }) => (
                  <label key={id} className="profile__effect-palette" style={{ '--effect-swatch': swatch ?? colors[0] }}>
                    <input
                      type="radio"
                      name={paletteField}
                      value={id}
                      checked={draft[paletteField] === id}
                      onChange={() => updateDraft({ [paletteField]: id })}
                    />
                    {t(`profile.${effect}Palettes.${id}`)}
                  </label>
                ))}
              </fieldset>
            ) : null}
            {canUseEffects && effect === 'decrypt' ? (
              <>
                <div className="profile__custom profile__decrypt-color">
                  <span>{t('profile.decryptAsciiColor')}</span>
                  <ColorInput
                    label={t('profile.decryptAsciiColor')}
                    value={draft.decrypt_ascii_color || DECRYPT_GREEN}
                    onChange={decrypt_ascii_color => updateDraft({ decrypt_ascii_color })}
                  />
                </div>
                <div className="profile__custom profile__decrypt-color">
                  <span>{t('profile.decryptGlowColor')}</span>
                  <ColorInput
                    label={t('profile.decryptGlowColor')}
                    value={draft.decrypt_glow_color || DECRYPT_GREEN}
                    onChange={decrypt_glow_color => updateDraft({ decrypt_glow_color })}
                  />
                </div>
                {draft.decrypt_ascii_color || draft.decrypt_glow_color ? (
                  <button
                    type="button"
                    className="profile__link profile__effect-action"
                    onClick={() => updateDraft({ decrypt_ascii_color: '', decrypt_glow_color: '' })}
                  >
                    <RotateCcw size={14} aria-hidden="true" /> {t('profile.resetDecryptColors')}
                  </button>
                ) : null}
              </>
            ) : null}
          </EditorSection>

          <EditorSection title={t('profile.photos')} icon={ImagePlus}>
            <div className="profile__editor-buttons">
              <button type="button" onClick={() => avatarInput.current?.click()}>
                <Camera size={15} /> {t('profile.changeAvatar')}
              </button>
              <button type="button" onClick={() => setGifTarget('avatar')} aria-expanded={gifTarget === 'avatar'}>
                <Film size={15} /> {t('profile.avatarGif')}
              </button>
              <button type="button" onClick={() => bannerInput.current?.click()}>
                <ImagePlus size={15} /> {t('profile.changeBanner')}
              </button>
              <button type="button" onClick={() => setGifTarget('banner')} aria-expanded={gifTarget === 'banner'}>
                <Film size={15} /> {t('profile.bannerGif')}
              </button>
              {hasBanner ? (
                <button type="button" onClick={() => updateDraft({ banner: '', banner_gif: null, banner_frame: DEFAULT_FRAME })}>
                  <X size={14} /> {t('profile.removeBanner')}
                </button>
              ) : null}
            </div>
            {draft.avatar !== '' && (draft.avatar_gif || draft.avatar || profile.avatar !== profile.login_avatar) ? (
              <button type="button" className="profile__link" onClick={() => updateDraft({ avatar: '', avatar_gif: undefined })}>
                {t('profile.useLoginAvatar')}
              </button>
            ) : null}
            <input ref={avatarInput} type="file" accept="image/jpeg,image/png,image/webp,image/avif" hidden onChange={event => pick(event, 'avatar')} />
            <input ref={bannerInput} type="file" accept="image/jpeg,image/png,image/webp,image/avif" hidden onChange={event => pick(event, 'banner')} />
            {gifTarget ? (
              <div className="profile__gifpick">
                <GifPicker
                  lang={t('profile.gifLang')}
                  labels={{
                    search: t('comments.gifSearch'),
                    empty: t('comments.gifEmpty'),
                    error: t('comments.gifError'),
                    close: t('comments.cancel')
                  }}
                  onClose={() => setGifTarget(null)}
                  onPick={id => {
                    updateDraft(gifTarget === 'avatar'
                      ? { avatar: undefined, avatar_gif: id }
                      : { banner_gif: { id, ...DEFAULT_FRAME } });
                    setGifTarget(null);
                  }}
                />
              </div>
            ) : null}
            {hasBanner ? (
              <>
                <span className="profile__label">{t('profile.frameBanner')}</span>
                {[
                  ['z', 'zoom', 1, 3, 0.05, '×'],
                  ['x', 'positionX', 0, 100, 1, '%'],
                  ['y', 'positionY', 0, 100, 1, '%']
                ].map(([axis, label, min, max, step, unit]) => (
                  <label className="profile__zoom" key={axis}>
                    {t(`profile.${label}`)}
                    <span aria-hidden="true">{position[axis]}{unit}</span>
                    <input
                      type="range"
                      min={min}
                      max={max}
                      step={step}
                      value={position[axis]}
                      onChange={event => updateDraft(framePatch({ ...position, [axis]: Number(event.target.value) }, bannerGif))}
                    />
                  </label>
                ))}
              </>
            ) : null}
          </EditorSection>

          <EditorSection title={t('profile.about')} icon={User}>
            <FontSelect
              name="name_font"
              label={t('profile.nameFont')}
              fonts={NAME_FONTS}
              previewFont={nameStyle}
              value={font}
              onChange={font => updateDraft({ font })}
            />
            <div className="profile__label profile__name-color">
              <span>{t('profile.nameColor')}</span>
              {draft.name_color ? (
                <button
                  type="button"
                  className="profile__name-reset"
                  aria-label={t('profile.resetNameColor')}
                  title={t('profile.resetNameColor')}
                  onClick={() => updateDraft({ name_color: '' })}
                >
                  <RotateCcw size={14} aria-hidden="true" />
                </button>
              ) : null}
            </div>
            <GradientPicker
              colors={nameColors(draft.name_color, profile.badge, card)}
              startLabel={t('profile.nameGradientStart')}
              endLabel={t('profile.nameGradientEnd')}
              active={Boolean(draft.name_color)}
              onChange={name_color => updateDraft({ name_color })}
            />

            <label className="profile__label" htmlFor="profile-bio">
              {t('profile.about')}
            </label>
            <textarea
              id="profile-bio"
              value={bio}
              maxLength={300}
              rows={4}
              placeholder={t('profile.bioPlaceholder')}
              onChange={event => updateDraft({ bio: event.target.value })}
            />
            <div className="profile__bio-foot">
              <span className="profile__md-hint">{t('profile.markdownHint')}</span>
              <span className="profile__count">{bio.length}/300</span>
            </div>

            <FontSelect
              name="bio_font"
              label={t('profile.bioFont')}
              fonts={BIO_FONTS}
              previewFont={bioStyle}
              value={bioFont}
              onChange={bio_font => updateDraft({ bio_font })}
            />
          </EditorSection>

          <EditorSection title={t('profile.privacy')} icon={Lock}>
            <label className="profile__toggle">
              <input
                type="checkbox"
                checked={privacy.profile}
                onChange={event => updateDraft({ privacy: { ...privacy, profile: event.target.checked } })}
              />
              <span>
                <strong>{t('profile.privateProfile')}</strong>
                <em>{t('profile.privateProfileHint')}</em>
              </span>
            </label>

            <label className="profile__toggle">
              <input
                type="checkbox"
                checked={privacy.favorites}
                onChange={event => updateDraft({ privacy: { ...privacy, favorites: event.target.checked } })}
              />
              <span>
                <strong>{t('profile.hideFavorites')}</strong>
                <em>{t('profile.hideFavoritesHint')}</em>
              </span>
            </label>
            <label className="profile__toggle">
              <input
                type="checkbox"
                checked={privacy.history}
                onChange={event => updateDraft({ privacy: { ...privacy, history: event.target.checked } })}
              />
              <span>
                <strong>{t('profile.hideHistory')}</strong>
                <em>{t('profile.hideHistoryHint')}</em>
              </span>
            </label>
            <label className="profile__toggle">
              <input
                type="checkbox"
                checked={privacy.comments}
                onChange={event => updateDraft({ privacy: { ...privacy, comments: event.target.checked } })}
              />
              <span>
                <strong>{t('profile.hideComments')}</strong>
                <em>{t('profile.hideCommentsHint')}</em>
              </span>
            </label>
          </EditorSection>
        </fieldset>
      </div>

      {error ? (
        <p className="profile__error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="profile__actions">
        <button type="button" className="profile__btn profile__btn--ghost" onClick={onCancel} disabled={saving}>
          {t('settings.cancel')}
        </button>
        <button type="submit" className="profile__btn" disabled={saving || preparingImage}>
          {saving ? <Loader2 size={14} className="profile__spin" /> : null}
          {saving ? t('settings.saving') : t('settings.save')}
        </button>
      </div>
    </form>
  );
}

const FAVS_VISIBLE = 8;

/** Muestra solo las primeras 8 favoritas; el resto se alcanza con scroll. */
function FavoritesGrid({ items, mine, onOpen, onRemove, onReorder, removeLabel }) {
  const t = useT();
  const list = useRef(null);
  const drag = useRef(null);
  const [maxHeight, setMaxHeight] = useState(null);
  const [announcement, setAnnouncement] = useState('');

  useLayoutEffect(() => {
    const el = list.current;
    if (!el || items.length <= FAVS_VISIBLE) {
      setMaxHeight(null);
      return undefined;
    }
    const measure = () => {
      const last = el.children[FAVS_VISIBLE - 1];
      if (!last) return;
      const pad = parseFloat(getComputedStyle(el).paddingBottom) || 0;
      setMaxHeight(Math.ceil(last.offsetTop + last.offsetHeight + pad));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [items.length]);

  const reorder = (from, to) => {
    if (!onReorder || from === to || to < 0 || to >= items.length) return;
    onReorder(from, to);
    setAnnouncement(t('profile.favoriteMoved', { title: items[from].title, n: to + 1 }));
  };

  const targetItem = target => target.closest('li[data-favorite-index]');

  const startDrag = event => {
    if (!event.isPrimary || event.button !== 0 || event.target.closest('.profile__fav-remove')) return;
    const item = targetItem(event.target);
    if (!item) return;
    drag.current = { id: event.pointerId, item, x: event.clientX, y: event.clientY, scroll: list.current.scrollTop };
    list.current.setPointerCapture(event.pointerId);
  };

  const updateDrag = event => {
    const current = drag.current;
    if (!current || current.id !== event.pointerId) return;
    const dx = event.clientX - current.x;
    const dy = event.clientY - current.y;
    if (!current.active && Math.hypot(dx, dy) < 6) return;
    current.active = true;
    current.item.classList.add('is-lifted');
    current.item.style.translate = `${dx}px ${dy + list.current.scrollTop - current.scroll}px`;
    const hit = document.elementFromPoint(event.clientX, event.clientY);
    const drop = hit && list.current.contains(hit) ? targetItem(hit) : null;
    current.drop?.classList.remove('is-drop-target');
    current.drop = drop;
    drop?.classList.add('is-drop-target');
  };

  const clearDrag = () => {
    const current = drag.current;
    if (!current) return;
    drag.current = null;
    current.item.classList.remove('is-lifted');
    current.item.style.removeProperty('translate');
    current.drop?.classList.remove('is-drop-target');
    if (list.current.hasPointerCapture(current.id)) list.current.releasePointerCapture(current.id);
    return current;
  };

  const finishDrag = event => {
    if (event.pointerId !== drag.current?.id) return;
    updateDrag(event);
    const current = clearDrag();
    if (current?.drop) reorder(Number(current.item.dataset.favoriteIndex), Number(current.drop.dataset.favoriteIndex));
  };

  const cancelPointerDrag = event => {
    if (event.pointerId === drag.current?.id) clearDrag();
  };

  const onKeyDown = event => {
    if (event.key === 'Escape' && drag.current) {
      event.preventDefault();
      clearDrag();
      return;
    }
    if (!event.shiftKey || !['ArrowLeft', 'ArrowRight'].includes(event.key) || event.target.closest('.profile__fav-remove')) return;
    const item = targetItem(event.target);
    if (!item) return;
    event.preventDefault();
    const from = Number(item.dataset.favoriteIndex);
    const direction = getComputedStyle(list.current).direction === 'rtl' ? -1 : 1;
    reorder(from, from + (event.key === 'ArrowRight' ? direction : -direction));
    requestAnimationFrame(() => {
      item.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      item.querySelector('button')?.focus({ preventScroll: true });
    });
  };

  return (
    <>
      {onReorder ? (
        <>
          <p className="profile__reorder-hint" id="profile-reorder-hint">{t('profile.reorderHint')}</p>
          <p className="profile__reorder-status" role="status">{announcement}</p>
        </>
      ) : null}
      <ul
        ref={list}
        className={`profile__favs${maxHeight ? ' profile__favs--scroll' : ''}${onReorder ? ' profile__favs--reorder' : ''}`}
        style={maxHeight ? { maxHeight } : undefined}
        onPointerDown={onReorder ? startDrag : undefined}
        onPointerMove={onReorder ? updateDrag : undefined}
        onPointerUp={onReorder ? finishDrag : undefined}
        onPointerCancel={onReorder ? cancelPointerDrag : undefined}
        onPointerLeave={onReorder ? cancelPointerDrag : undefined}
        onKeyDown={onReorder ? onKeyDown : undefined}
      >
        {items.map((fav, index) => (
          <li key={`${fav.media}:${fav.id}`} data-favorite-index={index}>
            <PosterButton
              item={fav}
              onOpen={onReorder ? undefined : onOpen}
              reorderHint={onReorder ? 'profile-reorder-hint' : undefined}
            />
            {mine ? (
              <button
                type="button"
                className="profile__fav-remove"
                aria-label={removeLabel}
                onClick={() => onRemove(fav)}
              >
                <X size={12} />
              </button>
            ) : null}
          </li>
        ))}
      </ul>
    </>
  );
}

export default function ProfilePanel({ target, onClose, onOpenTitle }) {
  const t = useT();
  const { locale } = useI18n();
  const { user } = useAuth();
  const [savedProfile, setProfile] = useState(null);
  const [state, setState] = useState('loading');
  const [draft, setDraft] = useState(null);
  const [hidingWatched, setHidingWatched] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const editing = Boolean(draft);
  const profile = draft && savedProfile ? {
    ...savedProfile,
    ...draft,
    avatar: gifUrl(draft.avatar_gif) || (draft.avatar === '' ? savedProfile.login_avatar : draft.avatar ?? savedProfile.avatar),
    watched: draft.hide_watched
      ? savedProfile.watched.filter(entry => !draft.hide_watched.some(item => item.id === entry.id && item.media === entry.media))
      : savedProfile.watched
  } : savedProfile;
  // Página ligera: los efectos salen quietos y el botón de reproducir los enciende.
  const { lite } = useTvMode();
  const [flamePaused, setFlamePaused] = useState(lite);
  const [wavesPaused, setWavesPaused] = useState(lite);
  const [bloomPaused, setBloomPaused] = useState(lite);
  const [thermalPaused, setThermalPaused] = useState(lite);
  const [wavePulse, setWavePulse] = useState(0);
  // Acceso completo (admin o concedido) o los efectos de recompensa de un logro fundador.
  const allowedEffects = Array.isArray(savedProfile?.effects)
    ? savedProfile.effects
    : savedProfile?.can_use_effects ? EFFECT_OPTIONS.map(([id]) => id) : [];
  const canUseEffects = allowedEffects.length > 0;
  const visibleEffect = profile?.private ? null : profile?.profile_effect;
  const showFlame = visibleEffect === 'flame-wrap';
  const showWaves = visibleEffect === 'waves';
  const showBloom = visibleEffect === 'bloom';
  const showThermal = visibleEffect === 'thermal';
  const showFoil = visibleEffect === 'holographic';
  const showHorizon = visibleEffect === 'horizon';
  const goldFoil = showFoil && profile.holographic_finish === 'gold';
  const showDecrypt = visibleEffect === 'decrypt';
  const effectLight = goldFoil ? true : showThermal || showFoil || showHorizon ? false : undefined;
  const [effectPaused, setEffectPaused, effectLabel] = showThermal ? [thermalPaused, setThermalPaused, 'Thermal']
    : showBloom ? [bloomPaused, setBloomPaused, 'Bloom']
    : showWaves ? [wavesPaused, setWavesPaused, 'Waves']
    : [flamePaused, setFlamePaused, 'Flame'];
  const holo = profile && !profile.private && BADGES.includes(profile.badge) && profile.profile_effect === 'hologram';
  const effectClass = holo ? 'profile__card--holographic' : '';
  const infoEffectClass = showDecrypt ? 'profile__card--decrypt'
    : showFlame ? 'profile__card--flame'
    : showWaves ? 'profile__card--waves' : effectClass;
  const closeRef = useRef(null);
  const editRef = useRef(null);
  const collectionRef = useRef(null);

  const endEditing = useCallback(() => {
    setDraft(null);
    editRef.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    let alive = true;
    setState('loading');
    setDraft(null);
    setFlamePaused(lite);
    setWavesPaused(lite);
    setBloomPaused(lite);
    setThermalPaused(lite);
    fetchProfile(target?.me ? { me: true } : target?.id ? { id: target.id } : { username: target?.username || '' })
      .then(data => {
        if (!alive) return;
        setProfile(data);
        setState('ready');
        if (data?.mine) requestAchievementCheck();
      })
      .catch(() => alive && setState('error'));
    return () => {
      alive = false;
    };
  }, [target, user?.id]);

  useEffect(() => {
    if (target?.achievements && state === 'ready') {
      collectionRef.current?.scrollIntoView({ block: 'nearest' });
      collectionRef.current?.querySelector('button')?.focus({ preventScroll: true });
    }
  }, [target, state]);

  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closeRef.current?.focus();
    return () => {
      document.body.style.overflow = previous;
    };
  }, []);

  useEffect(() => {
    const onKey = event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (editing) endEditing();
      else onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [editing, endEditing, onClose]);

  const joined = useMemo(() => {
    if (!profile?.joined) return '';
    try {
      return new Intl.DateTimeFormat(locale || 'es', {
        day: 'numeric',
        month: 'long',
        year: 'numeric'
      }).format(new Date(profile.joined * 1000));
    } catch {
      return '';
    }
  }, [profile?.joined, locale]);

  const book = state === 'ready' && profile && !profile.private;
  const theme = profileTheme(profile);
  const darkNameGradient = showBloom || goldFoil;
  const hasNameGradient = Boolean(profile?.name_color || (darkNameGradient && BADGES.includes(profile?.badge)));
  const nameGradient = hasNameGradient
    ? nameColors(profile.name_color, profile.badge, profile.card).map(color =>
        darkNameGradient ? `color-mix(in srgb, ${color} 36%, #171022)` : color
      ).join(', ')
    : '';

  const startEditing = () => {
    if (editing) {
      document.getElementById('profile-editor-title')?.focus({ preventScroll: true });
      return;
    }
    setDraft({
      bio: profile.bio || '',
      accent: profile.accent || 'azul',
      font: profile.font || '',
      name_color: profile.name_color || '',
      bio_font: profile.bio_font || '',
      card: profile.card || '',
      ring: profile.ring || '',
      profile_effect: profile.profile_effect === 'hologram' && !BADGES.includes(profile.badge) && canUseEffects
        ? 'none'
        : profile.profile_effect || 'hologram',
      // Solo los ajustes de los efectos que esta cuenta puede usar (el servidor rechaza el resto).
      ...(allowedEffects.includes('flame-wrap') ? { flame_color: profile.flame_color || '' } : {}),
      ...(allowedEffects.includes('waves') ? { wave_palette: profile.wave_palette || 'aurora' } : {}),
      ...(allowedEffects.includes('bloom') ? { bloom_palette: profile.bloom_palette || DEFAULT_BLOOM_PALETTE } : {}),
      ...(allowedEffects.includes('thermal') ? { thermal_palette: profile.thermal_palette || DEFAULT_THERMAL_PALETTE } : {}),
      ...(allowedEffects.includes('holographic')
        ? { holographic_finish: profile.holographic_finish || DEFAULT_HOLOGRAPHIC_FINISH }
        : {}),
      ...(allowedEffects.includes('decrypt')
        ? { decrypt_ascii_color: profile.decrypt_ascii_color || '', decrypt_glow_color: profile.decrypt_glow_color || '' }
        : {}),
      banner_gif: profile.banner_gif ?? null,
      banner_frame: profile.banner_frame ?? DEFAULT_FRAME,
      privacy: { profile: false, favorites: false, history: false, comments: false, ...profile.privacy },
      favorites: profile.favorites || []
    });
  };

  const updateDraft = fields => {
    setDraft(current => current && { ...current, ...fields });
  };

  const openTitle = item => {
    onClose();
    onOpenTitle?.(item);
  };

  const removeFavorite = async fav => {
    const favorites = profile.favorites.filter(item => !(item.id === fav.id && item.media === fav.media));
    if (editing) {
      updateDraft({ favorites });
      return;
    }
    try {
      setProfile(await saveProfile({ favorites }));
    } catch {
      /* se queda como estaba */
    }
  };

  const reorderFavorites = (from, to) => {
    setDraft(current => {
      if (!current) return current;
      const favorites = [...current.favorites];
      const [item] = favorites.splice(from, 1);
      favorites.splice(to, 0, item);
      return { ...current, favorites };
    });
  };

  const hideWatched = async ({ id, media }) => {
    const item = { id, media };
    setHistoryError(false);
    if (editing) {
      setDraft(current => current && {
        ...current,
        hide_watched: [...(current.hide_watched || []), item]
      });
      return;
    }
    if (hidingWatched) return;
    setHidingWatched(true);
    try {
      setProfile(await saveProfile({ hide_watched: [item] }));
    } catch {
      setHistoryError(true);
    } finally {
      setHidingWatched(false);
    }
  };

  return createPortal(
    <div className="profile" onMouseDown={event => event.target === event.currentTarget && onClose()}>
      <section
        className={`profile__workspace${book ? ' profile__workspace--book' : ''}${editing ? ' profile__workspace--editing' : ''}`}
        style={theme.style}
        role="dialog"
        aria-modal="true"
        aria-label={t('profile.title')}
      >
        {draft ? (
          <Editor
            profile={savedProfile}
            draft={draft}
            updateDraft={updateDraft}
            canUseEffects={canUseEffects}
            allowedEffects={allowedEffects}
            onReplayWaves={() => {
              setWavesPaused(false);
              setWavePulse(pulse => pulse + 1);
            }}
            onCancel={endEditing}
            onDone={next => {
              setProfile(next);
              endEditing();
            }}
          />
        ) : null}
        <div className={`profile__dialog${book ? ' profile__dialog--book' : ''}${(effectLight ?? (theme.light || showBloom)) ? ' profile__dialog--light' : ''}${showBloom ? ' profile__dialog--bloom' : ''}${showThermal ? ' profile__dialog--thermal' : ''}${showFoil ? ' profile__dialog--foil' : ''}${goldFoil ? ' profile__dialog--foil-gold' : ''}${showHorizon ? ' profile__dialog--horizon' : ''}${showDecrypt ? ' profile__dialog--decrypt' : ''}`}>
          <button
            ref={closeRef}
            type="button"
            className="profile__close"
            onClick={onClose}
            aria-label={t('common.close')}
          >
            <X size={17} />
          </button>

          {state === 'loading' ? (
            <div className="profile__state">
              <Loader2 size={22} className="profile__spin" />
            </div>
          ) : state === 'error' || !profile ? (
            <div className="profile__state">{t('profile.notFound')}</div>
          ) : (
            <div
              className="profile__book"
              style={showDecrypt ? { '--decrypt-glow': profile.decrypt_glow_color || DECRYPT_GREEN } : undefined}
            >
              {showDecrypt ? (
                <ProfileDecrypt
                  asciiColor={profile.decrypt_ascii_color}
                  glowColor={profile.decrypt_glow_color}
                  handle={profile.username ? `@${profile.username}` : ''}
                />
              ) : null}
              {showBloom ? <ProfileBloom palette={profile.bloom_palette} paused={bloomPaused} /> : null}
              {showThermal ? <ProfileThermal palette={profile.thermal_palette} paused={thermalPaused} /> : null}
              {showFoil ? <ProfileHolographic finish={profile.holographic_finish} /> : null}
              {showHorizon ? <ProfileHorizon /> : null}
              <div className="profile__page profile__page--left">
                <Banner
                  profile={profile}
                  onFrame={editing ? position => updateDraft(framePatch(position, profile.banner_gif)) : null}
                />
                <div className="profile__head">
                  <span className={`profile__avatar${profile.ring ? ' profile__avatar--ring' : ''}`} style={ringStyle(profile.ring)}>
                    {profile.avatar ? (
                      <img src={profile.avatar} alt="" referrerPolicy="no-referrer" />
                    ) : (
                      <b>{profile.name.slice(0, 1)}</b>
                    )}
                  </span>
                  {profile.mine ? (
                    <button
                      ref={editRef}
                      type="button"
                      className="profile__btn profile__btn--ghost"
                      aria-expanded={editing}
                      aria-controls={editing ? 'profile-editor' : undefined}
                      onClick={startEditing}
                    >
                      <Pencil size={14} />
                      {t('profile.edit')}
                    </button>
                  ) : null}
                  {profile.mine && !editing ? (
                    <button
                      type="button"
                      className="profile__btn profile__btn--ghost"
                      onClick={() => {
                        onClose();
                        openFriends();
                      }}
                    >
                      <Users size={14} />
                      {t('friends.title')}
                    </button>
                  ) : null}
                  {!profile.mine && profile.friend ? (
                    <FriendButton username={profile.username} relation={profile.friend} onOpenChat={onClose} />
                  ) : null}
                </div>

                <div className={cardClass(profile.card, infoEffectClass, theme.light, effectLight)}>
                  {showWaves ? (
                    <ProfileWaves palette={profile.wave_palette || 'aurora'} pulse={wavePulse} paused={wavesPaused} />
                  ) : null}
                  {showFlame ? <ProfileFlame color={profile.flame_color || theme.style['--pf-a']} paused={flamePaused} /> : null}
                  {showHorizon ? (
                    <div className="profile__horizon-controls">
                      <button type="button" className="profile__horizon-action profile__horizon-plant"
                        aria-label={t('profile.plantHorizon')} title={t('profile.plantHorizonHint')}>
                        <Flower2 size={15} aria-hidden="true" />
                      </button>
                      <button type="button" className="profile__horizon-action profile__horizon-clear"
                        aria-label={t('profile.clearHorizon')} title={t('profile.clearHorizon')}>
                        <Eraser size={15} aria-hidden="true" />
                      </button>
                    </div>
                  ) : null}
                  {showFoil ? (
                    <button type="button" className="profile__effect-toggle profile__foil-control"
                      aria-label={t('profile.tiltHolographic')} title={t('profile.tiltHolographic')}>
                      <Move size={15} aria-hidden="true" />
                    </button>
                  ) : null}
                  {showWaves || showFlame || showBloom || showThermal ? (
                    <button
                      type="button"
                      className="profile__effect-toggle"
                      aria-label={t(`profile.${effectPaused ? 'play' : 'pause'}${effectLabel}`)}
                      onClick={() => setEffectPaused(paused => !paused)}
                    >
                      {effectPaused ? <Play size={14} /> : <Pause size={14} />}
                    </button>
                  ) : null}
                  <div className="profile__namerow">
                    <h2
                      className={`profile__name ${hasNameGradient ? 'profile__name--gradient' : nameClass(profile.badge)}`}
                      style={{
                        ...nameStyle(profile.font),
                        '--pf-name-gradient': hasNameGradient ? `linear-gradient(90deg, ${nameGradient})` : undefined
                      }}
                    >
                      {profile.name}
                    </h2>
                    {!profile.private ? (
                      <AchievementMedals ref={collectionRef} items={profile.achievements} className="profile__medals" />
                    ) : null}
                  </div>
                  {profile.username ? <p className="profile__handle">@{profile.username}</p> : null}
                  {profile.mine && !profile.username ? (
                    <button
                      type="button"
                      className="profile__link"
                      onClick={() => {
                        onClose();
                        window.dispatchEvent(new Event('kinora:settings'));
                      }}
                    >
                      {t('profile.pickUsername')}
                    </button>
                  ) : null}
                  {profile.mine &&
                  (profile.privacy?.profile || profile.privacy?.favorites || profile.privacy?.history || profile.privacy?.comments) ? (
                    <p className="profile__privnote">
                      <Lock size={12} />
                      {profile.privacy.profile
                        ? t('profile.youArePrivate')
                        : profile.privacy.favorites && profile.privacy.history
                          ? t('profile.yourListsPrivate')
                          : profile.privacy.favorites
                            ? t('profile.yourFavoritesPrivate')
                            : profile.privacy.history
                              ? t('profile.yourHistoryPrivate')
                              : t('profile.yourCommentsPrivate')}
                    </p>
                  ) : null}

                  {!profile.mine && !profile.private && profile.privacy?.profile ? (
                    <p className="profile__privnote">
                      <Lock size={12} aria-hidden="true" />
                      {t('profile.privateProfile')}
                    </p>
                  ) : null}

                  {profile.private ? (
                    <div className="profile__private">
                      <Lock size={18} />
                      {t('profile.isPrivate')}
                    </div>
                  ) : (
                    <>
                      <div className="profile__stats">
                        {joined ? (
                          <span>
                            <Calendar size={13} />
                            {t('profile.joined', { date: joined })}
                          </span>
                        ) : null}
                      </div>
                      <div className="profile__stats">
                        <span>
                          <MessageCircle size={13} />
                          {t('profile.comments', { n: profile.stats.comments })}
                        </span>
                        <span>
                          <Heart size={13} />
                          {t('profile.likes', { n: profile.stats.likes })}
                        </span>
                      </div>

                      <h3 className="profile__section">{t('profile.about')}</h3>
                      {profile.bio ? (
                        <MiniMarkdown text={profile.bio} className="profile__bio" style={bioStyle(profile.bio_font)} />
                      ) : (
                        <p className="profile__bio is-empty">{t('profile.noBio')}</p>
                      )}

                      <h3 className="profile__section">
                        <MessageCircle size={13} />
                        {t('profile.recent')}
                      </h3>
                      {profile.comments_hidden ? (
                        <p className="profile__soon profile__soon--lock">
                          <Lock size={13} aria-hidden="true" />
                          {t('profile.commentsArePrivate')}
                        </p>
                      ) : profile.recent.length ? (
                        <ul className="profile__recent" tabIndex={0} aria-label={t('profile.recent')}>
                          {profile.recent.map(item => (
                            <li key={item.id}>
                              <TitleLink titleKey={item.title_key} onOpen={openTitle} />
                              {item.body ? (
                                <p>
                                  <RichText text={item.body} seekable={false} />
                                </p>
                              ) : null}
                              {item.gif ? <GifImage id={item.gif} className="profile__gif" /> : null}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="profile__soon">{t('profile.noComments')}</p>
                      )}
                    </>
                  )}
                </div>
              </div>
              {book ? (
                <div className="profile__page profile__page--right">
                  {profile.lists_hidden ? (
                    <div className="profile__private">
                      <Lock size={18} />
                      {t('profile.listsArePrivate')}
                    </div>
                  ) : (
                    <>
                      <h3 className="profile__section profile__section--page">
                        <Heart size={13} />
                        {t('profile.favorites')}
                        {profile.favorites.length ? (
                          <span className="profile__chip">{profile.favorites.length}</span>
                        ) : null}
                      </h3>
                      {profile.favorites_hidden ? (
                        <p className="profile__soon profile__soon--lock">
                          <Lock size={13} />
                          {t('profile.favoritesArePrivate')}
                        </p>
                      ) : profile.favorites.length ? (
                        <FavoritesGrid
                          items={profile.favorites}
                          mine={profile.mine}
                          onOpen={openTitle}
                          onRemove={removeFavorite}
                          onReorder={editing ? reorderFavorites : undefined}
                          removeLabel={t('profile.remove')}
                        />
                      ) : (
                        <p className="profile__soon">
                          {profile.mine ? t('profile.noFavoritesMine') : t('profile.noFavorites')}
                        </p>
                      )}

                      <h3 className="profile__section profile__section--page">
                        <Eye size={13} />
                        {t('profile.watched')}
                        {profile.watched?.length ? <span className="profile__chip">{profile.watched.length}</span> : null}
                      </h3>
                      {profile.history_hidden ? (
                        <p className="profile__soon profile__soon--lock">
                          <Lock size={13} />
                          {t('profile.historyIsPrivate')}
                        </p>
                      ) : profile.watched?.length ? (
                        <HistoryList
                          items={profile.watched}
                          onOpen={openTitle}
                          onHide={profile.mine ? hideWatched : undefined}
                          hiding={hidingWatched}
                        />
                      ) : (
                        <p className="profile__soon">
                          {profile.mine ? t('profile.noWatchedMine') : t('profile.noWatched')}
                        </p>
                      )}
                      {historyError ? <p className="profile__error" role="alert">{t('profile.hideWatchedError')}</p> : null}
                    </>
                  )}
                </div>
              ) : null}
            </div>
          )}
        </div>
      </section>
    </div>,
    document.body
  );
}
