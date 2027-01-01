import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, Heart, Plus, Search } from 'lucide-react';
import AdPanel, { ResponsiveBanner } from './AdPanel';
import BranchedMenu from './BranchedMenu';
import { mediaCommand } from '../lib/tvKeys';
import { AD_CREATIVES, useMediaQuery } from '../lib/ads';
import ChatPanel from './ChatPanel';
import FilterSelect from './FilterSelect';
import StreamPlayer from './StreamPlayer';
import ShareMenu from './ShareMenu';
import TvChannelGuide from './TvChannelGuide';
import {
  channelCatalog,
  channelPath,
  channelSlug,
  findChannelBySlug,
  initials,
  knownTvCatalogs,
  loadChannelStreams,
  loadTvCatalog,
  markColors,
  reportChannel,
  tvPlusWatchUrl
} from '../lib/tv';
import { favoriteAfterLogin, setFavorite, useTvFavorites } from '../lib/tvFavorites';
import { slugify } from '../lib/routes';
import { isPlaybackVerificationError } from '../lib/media';
import { useRouteSeo } from '../lib/seo';
import { requestLogin, useAuth } from '../lib/auth';
import { useLiveTvPulse } from '../lib/achievements';
import { isTvAppOnTv, isTvDevice } from '../lib/tvDevice';
import { useTvMode } from '../lib/tvMode';
import { useI18n } from '../i18n';
import { randomVerse } from '../lib/verses';
import './TvView.css';

const EMPTY_LIST = [];

/** Logo del canal: imagen del catálogo o monograma con sus iniciales. */
function ChannelMark({ channel, size = 22 }) {
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    setBroken(false);
  }, [channel?.logo]);

  const logo = !broken && channel?.logo ? channel.logo : '';
  if (logo) {
    const brand = /kinora-logo\.(?:png|svg)$/i.test(logo);
    return (
      <img
        className={`tv__mark${brand ? ' tv__mark--brand' : ''}`}
        src={logo}
        alt=""
        width={size}
        height={size}
        loading="lazy"
        decoding="async"
        onError={() => setBroken(true)}
      />
    );
  }
  const { a, b } = markColors(channel?.color || channel?.name);
  return (
    <span
      className="tv__mark tv__mark--mono"
      style={{ '--mark-a': channel?.color || a, '--mark-b': b, width: size, height: size, fontSize: Math.round(size * 0.38) }}
      aria-hidden="true"
    >
      {initials(channel?.name)}
    </span>
  );
}

function OverlayThumb({ target }) {
  const thumbRef = useRef(null);
  const [visible, setVisible] = useState(false);
  const [present, setPresent] = useState(false);

  useEffect(() => {
    const el = target.current;
    const thumb = thumbRef.current;
    if (!el || !thumb) return undefined;

    let raf = 0;
    let hideTimer = 0;

    const place = () => {
      raf = 0;
      const total = el.scrollHeight;
      const view = el.clientHeight;
      const scrollable = total - view;
      if (scrollable <= 6) {
        setPresent(false);
        return;
      }
      const height = Math.max(28, (view / total) * view);
      thumb.style.top = `${el.offsetTop + 4}px`;
      thumb.style.height = `${height.toFixed(1)}px`;
      thumb.style.transform = `translate3d(0, ${((el.scrollTop / scrollable) * (view - height)).toFixed(1)}px, 0)`;
      setPresent(true);
    };

    const wake = () => {
      if (!raf) raf = window.requestAnimationFrame(place);
      setVisible(true);
      window.clearTimeout(hideTimer);
      hideTimer = window.setTimeout(() => setVisible(false), 950);
    };

    place();
    el.addEventListener('scroll', wake, { passive: true });
    const ro = new ResizeObserver(wake);
    ro.observe(el);
    ro.observe(el.parentElement);

    return () => {
      window.clearTimeout(hideTimer);
      if (raf) window.cancelAnimationFrame(raf);
      el.removeEventListener('scroll', wake);
      ro.disconnect();
    };
  }, [target]);

  return <span ref={thumbRef} className={`tv__scroll${visible && present ? ' is-visible' : ''}`} aria-hidden="true" />;
}

/** Hueco con forma de canales mientras llega la lista. */
function ChannelsSkeleton({ rows = false }) {
  return (
    <div className={`tv__sk-list${rows ? ' tv__sk-list--rows' : ''}`} aria-hidden="true">
      {rows ? null : (
        <div className="tv__sk-chips">
          {[92, 118, 164, 136, 150, 104].map(width => <span key={width} className="tv__sk" style={{ width }} />)}
        </div>
      )}
      <div className={rows ? undefined : 'tv__grid'}>
        {Array.from({ length: rows ? 9 : 18 }, (_, index) => (
          <div key={index} className="tv__sk-card">
            <span className="tv__sk tv__sk--logo" />
            <span className="tv__sk tv__sk--line" style={{ width: `${46 + (index * 17) % 38}%` }} />
          </div>
        ))}
      </div>
    </div>
  );
}

const CHANNEL_PAGE_SIZE = 24;
// Pestaña propia de cada cuenta, delante de las categorías del catálogo.
const FAVORITES = 'favoritos';
// Guía del modo TV: rejilla grande que se amplía por bloques.
const GUIDE_PAGE_SIZE = 30;
// Solo los celulares conservan el menú lateral original; PC y TV usan la guía.
// Un celular girado mide más de 760 px de ancho: sin la segunda condición
// cambiaba al diseño de guía, el reproductor se desmontaba y se perdía la
// pantalla completa justo al rotar para ver el video.
const PHONE_QUERY = '(max-width: 760px), (max-height: 500px) and (pointer: coarse)';

function usePhone() {
  const [phone, setPhone] = useState(() =>
    typeof window !== 'undefined' && Boolean(window.matchMedia?.(PHONE_QUERY).matches));
  useEffect(() => {
    const query = window.matchMedia?.(PHONE_QUERY);
    if (!query) return undefined;
    // En pantalla completa nunca se cambia de diseño (remontaría el reproductor).
    const update = () => {
      if (!document.fullscreenElement && !document.webkitFullscreenElement) setPhone(query.matches);
    };
    update();
    query.addEventListener?.('change', update);
    document.addEventListener('fullscreenchange', update);
    document.addEventListener('webkitfullscreenchange', update);
    return () => {
      query.removeEventListener?.('change', update);
      document.removeEventListener('fullscreenchange', update);
      document.removeEventListener('webkitfullscreenchange', update);
    };
  }, []);
  return phone;
}

export default function TvView({ slug = '', onSelectChannel }) {
  const { t, locale } = useI18n();
  const menuRef = useRef(null);
  const mainRef = useRef(null);
  const [roomAction, setRoomAction] = useState(null);
  const [preferredLanguage, setPreferredLanguage] = useState('es');
  const [catalogs, setCatalogs] = useState(knownTvCatalogs);
  const [catalogTries, setCatalogTries] = useState(0);
  const [catalogErrors, setCatalogErrors] = useState({});
  const [country, setCountry] = useState('');
  const [query, setQuery] = useState('');
  const [limits, setLimits] = useState({});
  const { active: tvMode } = useTvMode();
  const phone = usePhone();
  // En un celular con el modo TV encendido se conserva su menú: la guía es para pantallas grandes.
  const guide = !phone || (tvMode && (isTvDevice() || isTvAppOnTv()));
  // El video mide 46vh (máx. 520 px): solo en pantallas altas cabe el 300×250 bajo el versículo.
  const tallScreen = useMediaQuery('(min-height: 1000px)');
  // En un Fire TV (960 × 540) el anuncio se sale del escenario y tapa la guía.
  const lowScreen = useMediaQuery('(max-height: 640px)');
  // Tras pulsar «Reproducir» una vez, los demás canales arrancan solos y en vez
  // de la portada se muestra un versículo junto al video.
  const [everStarted, setEverStarted] = useState(false);
  // Sala con amigos abierta: su chat va junto al video y la ficha del canal
  // se compacta. ChatPanel monta un .chatpanel__dock en el contenedor.
  const [chatBox, setChatBox] = useState(null);
  const [roomOpen, setRoomOpen] = useState(false);
  useEffect(() => {
    if (!chatBox) return undefined;
    const update = () => setRoomOpen(Boolean(chatBox.querySelector('.chatpanel__dock')));
    update();
    const observer = new MutationObserver(update);
    observer.observe(chatBox, { childList: true });
    return () => observer.disconnect();
  }, [chatBox]);
  // El escenario queda fijo arriba: la navegación con flechas debe dejar
  // las tarjetas por debajo de él (scroll-padding en App/TvView.css).
  useLayoutEffect(() => {
    if (!guide) return undefined;
    document.documentElement.setAttribute('data-tv-guide', '');
    return () => document.documentElement.removeAttribute('data-tv-guide');
  }, [guide]);
  const [guideCategory, setGuideCategory] = useState('');
  const [guideLimit, setGuideLimit] = useState(GUIDE_PAGE_SIZE);
  const playbackRequest = useRef(null);
  const [playback, setPlayback] = useState(null);
  const language = preferredLanguage === 'all' ? 'all' : channelCatalog(slug) ?? preferredLanguage;
  // Con la copia guardada a la vista, un fallo al renovarla no se nota.
  const catalogError = !catalogs[language] && catalogErrors[language];
  const loadingCatalog = !catalogs[language] && !catalogError;

  useEffect(() => {
    const request = new AbortController();
    const show = categories => {
      if (!request.signal.aborted) setCatalogs(current => ({ ...current, [language]: categories }));
    };
    loadTvCatalog(language, request.signal, show)
      .then(show)
      .catch(() => {
        if (!request.signal.aborted) setCatalogErrors(current => ({ ...current, [language]: true }));
      });
    return () => request.abort();
  }, [language, catalogTries]);

  const userId = useAuth()?.user?.id;
  const favorites = useTvFavorites(userId);
  const categories = catalogs[language] ?? EMPTY_LIST;
  const channels = useMemo(() => categories.flatMap(category => category.channels), [categories]);
  const countries = useMemo(() => {
    const names = typeof Intl.DisplayNames === 'function' ? new Intl.DisplayNames([locale], { type: 'region' }) : null;
    return [...new Set(channels.map(channel => channel.country).filter(Boolean))]
      .map(code => ({ value: code, label: names?.of(code) ?? code }))
      .sort((a, b) => a.label.localeCompare(b.label, locale));
  }, [channels, locale]);
  const countryFilter = countries.some(option => option.value === country) ? country : '';
  const channelCount = countryFilter ? channels.filter(channel => channel.country === countryFilter).length : channels.length;
  // Un favorito de otro idioma abre sin esperar la lista de ese idioma.
  const requested = findChannelBySlug(slug, channels) ?? findChannelBySlug(slug, favorites.channels);
  const linkedCatalog = slug.startsWith('en-') || slug.startsWith('intl-');
  // Sin canal elegido se queda el primero que salió, aunque la lista se renueve debajo.
  const firstChannel = useRef({});
  const fallback = channels.find(channel => channel.id === firstChannel.current[language]) ?? channels[0];
  if (fallback) firstChannel.current[language] = fallback.id;
  const active = requested ?? (loadingCatalog || linkedCatalog ? null : fallback);
  const seoRoute = useMemo(() => ({ name: 'tv', slug }), [slug]);
  useRouteSeo({ route: loadingCatalog || catalogError ? null : seoRoute, channel: requested, t, locale });
  const category = categories.find(entry => entry.id === active?.categoryId);
  const activeId = active?.id;
  const verse = useMemo(() => (activeId ? randomVerse() : null), [activeId]);
  const activePlayback = playback?.id === activeId ? playback : null;
  const loadStreams = useCallback(async () => {
    if (!activeId) return false;
    playbackRequest.current?.abort();
    const request = new AbortController();
    playbackRequest.current = request;
    setPlayback({ id: activeId, loading: true, streams: EMPTY_LIST });
    try {
      const result = await loadChannelStreams(activeId, request.signal);
      if (request.signal.aborted) return false;
      const streams = result.streams ?? EMPTY_LIST;
      setPlayback({ id: activeId, loading: false, streams, watchUrl: tvPlusWatchUrl(result.watch_url) });
      return streams.length > 0;
    } catch (error) {
      if (!request.signal.aborted) {
        setPlayback({ id: activeId, loading: false, streams: EMPTY_LIST,
          limited: error.status === 429 || error.message === 'tv_busy' ? Date.now() : 0,
          verificationRequired: isPlaybackVerificationError(error) });
      }
      return false;
    }
  }, [activeId]);

  useEffect(() => () => playbackRequest.current?.abort(), [activeId]);
  // Un aviso por canal y resultado: `playing` se repite tras cada pausa.
  const reported = useRef('');
  const reportOutcome = useCallback(played => {
    const mark = `${activeId}:${played}`;
    if (!activeId || reported.current === mark) return;
    reported.current = mark;
    reportChannel(activeId, played);
  }, [activeId]);
  // Límite de zapping: el servidor libera cupo en segundos (ventana deslizante),
  // así que se reintenta solo en vez de dejar el aviso hasta recargar la página.
  // Un intento rechazado no consume cupo.
  const limitedAt = activePlayback?.limited || 0;
  useEffect(() => {
    if (!limitedAt) return undefined;
    const timer = setTimeout(loadStreams, 8000);
    return () => clearTimeout(timer);
  }, [limitedAt, loadStreams]);
  useLiveTvPulse(Boolean(userId));
  const term = slugify(query);
  const favoriteMatches = useMemo(() => favorites.channels.filter(channel =>
    (!countryFilter || channel.country === countryFilter) && (!term || slugify(channel.name).includes(term))),
  [favorites.channels, countryFilter, term]);
  const menuItems = useMemo(() => [
    { id: FAVORITES, label: t('tv.favorites'), channels: favorites.channels },
    ...categories
  ].flatMap(entry => {
    const matches = entry.channels.filter(channel =>
      (!countryFilter || channel.country === countryFilter) && (!term || slugify(channel.name).includes(term)));
    if (!matches.length) return [];
    const limit = limits[entry.id] ?? CHANNEL_PAGE_SIZE;
    const visible = matches.slice(0, limit);
    const selected = matches.find(channel => channel.id === active?.id);
    if (selected && !visible.includes(selected)) visible.unshift(selected);
    const children = visible.map(channel => ({
      value: channel.id,
      label: channel.name,
      icon: <ChannelMark channel={channel} size={18} />
    }));
    if (matches.length > limit) {
      children.push({
        value: `more:${entry.id}`,
        label: t('browse.loadMore'),
        icon: <Plus size={17} />,
        action: () => setLimits(current => ({ ...current, [entry.id]: limit + CHANNEL_PAGE_SIZE }))
      });
    }
    return [{
      value: entry.id,
      label: entry.label,
      children
    }];
  }), [categories, favorites.channels, countryFilter, term, limits, active?.id, t]);
  const openIndex = Math.max(0, menuItems.findIndex(entry => entry.value === category?.id));
  const favoritesInMenu = menuItems[0]?.value === FAVORITES;

  // Guía (PC y modo TV): categorías como pestañas con su número de canales y una
  // rejilla navegable con flechas (el árbol lateral era incómodo con control).
  const guideGroups = useMemo(() => {
    if (!guide) return EMPTY_LIST;
    return categories.map(entry => ({
      id: entry.id,
      label: entry.label,
      channels: entry.channels.filter(channel =>
        (!countryFilter || channel.country === countryFilter) && (!term || slugify(channel.name).includes(term)))
    })).filter(entry => entry.channels.length);
  }, [guide, categories, countryFilter, term]);
  const onFavorites = Boolean(userId) && guideCategory === FAVORITES;
  const guideSelected = onFavorites || guideGroups.some(entry => entry.id === guideCategory) ? guideCategory : '';
  const guideMatches = useMemo(() => {
    if (onFavorites) return favoriteMatches;
    const seen = new Set();
    return guideGroups
      .filter(entry => !guideSelected || entry.id === guideSelected)
      .flatMap(entry => entry.channels)
      .filter(channel => !seen.has(channel.id) && seen.add(channel.id));
  }, [guideGroups, guideSelected, onFavorites, favoriteMatches]);
  const guideTotal = guideGroups.reduce((sum, entry) => sum + entry.channels.length, 0);
  const guideVisible = guideMatches.slice(0, guideLimit);
  const pickGuideCategory = id => {
    setGuideCategory(id);
    setGuideLimit(GUIDE_PAGE_SIZE);
  };

  const pickChannel = channel => {
    // Un favorito puede ser de otro idioma: la lista de canales pasa al suyo.
    if (language !== 'all' && !channels.some(entry => entry.id === channel.id)) {
      setPreferredLanguage(channelCatalog(channelSlug(channel)) ?? channel.language ?? 'es');
      setCountry('');
      setLimits({});
    }
    onSelectChannel?.(channel);
  };

  // Botones de canal del control (y del celular): recorren lo que se ve en la guía.
  const zap = useRef(null);
  zap.current = step => {
    const list = guideMatches.length ? guideMatches : category?.channels ?? [];
    if (!list.length) return;
    const index = list.findIndex(channel => channel.id === active?.id);
    pickChannel(list[index < 0 ? 0 : (index + step + list.length) % list.length]);
  };
  useEffect(() => {
    if (!tvMode) return undefined;
    const onKey = event => {
      const command = event.defaultPrevented ? '' : mediaCommand(event);
      if (command !== 'chup' && command !== 'chdown') return;
      event.preventDefault();
      zap.current(command === 'chup' ? 1 : -1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [tvMode]);

  const changeLanguage = next => {
    if (next === language) return;
    setPreferredLanguage(next);
    setCountry('');
    setQuery('');
    setLimits({});
    setGuideCategory('');
    setGuideLimit(GUIDE_PAGE_SIZE);
    const first = catalogs[next]?.[0]?.channels[0];
    onSelectChannel?.(first ?? null);
  };

  const shareUrl = typeof window === 'undefined' || !active ? '' : `${window.location.origin}${channelPath(active)}`;

  const languageButtons = (
    <div className="tv__languages" role="group" aria-label={t('tv.channelLanguage')}>
      <button type="button" lang="es" aria-pressed={language === 'es'} onClick={() => changeLanguage('es')}>
        Español
      </button>
      <button type="button" lang="en" aria-pressed={language === 'en'} onClick={() => changeLanguage('en')}>
        English
      </button>
      <button type="button" aria-pressed={language === 'intl'} onClick={() => changeLanguage('intl')}>
        {t('tv.otherLanguages')}
      </button>
      <button type="button" aria-pressed={language === 'all'} onClick={() => changeLanguage('all')}>
        {t('common.all')}
      </button>
    </div>
  );
  const countrySelect = countries.length ? (
    <FilterSelect
      className="tv__country"
      label={t('tv.channelCountry')}
      value={countryFilter}
      options={countries}
      anyLabel={t('tv.allCountries')}
      onChange={next => {
        setCountry(next);
        setLimits({});
      }}
      portal
    />
  ) : null;
  const searchBox = (
    <label className="tv__channel-search">
      <Search size={15} aria-hidden="true" />
      <input
        type="search"
        aria-label={t('tv.searchChannels')}
        placeholder={t('tv.searchChannels')}
        value={query}
        onChange={event => {
          setQuery(event.target.value);
          setLimits({});
        }}
      />
    </label>
  );
  const catalogStatus = catalogError ? (
    <button
      type="button"
      className="tv__catalog-retry"
      onClick={() => {
        setCatalogErrors(current => ({ ...current, [language]: false }));
        setCatalogTries(value => value + 1);
      }}
    >
      {t('tv.retryChannels')}
    </button>
  ) : null;
  const countLine = total => (
    <p role="status">
      {loadingCatalog ? t('tv.loadingChannels') : catalogError ? '' : t('tv.channels', { n: total.toLocaleString(locale) })}
    </p>
  );
  const screen = (
    <div className="tv__screen playback-dock">
      <StreamPlayer
        key={active?.id ?? 'tv'}
        streams={activePlayback?.streams ?? EMPTY_LIST}
        live
        title={active?.name}
        castId={active ? `live:${active.id}` : ''}
        autoPlay={false}
        emptyText={t(activePlayback?.verificationRequired ? 'player.verificationRequired'
          : activePlayback?.limited ? 'tv.playbackLimited'
          : activePlayback?.watchUrl && !activePlayback.streams.length ? 'tv.externalSignal' : 'tv.noSignalTitle')}
        loading={(!active && loadingCatalog) || Boolean(activePlayback?.loading)}
        onRequestStreams={active?.playable && (!activePlayback || activePlayback.limited) ? () => {
          setEverStarted(true);
          return loadStreams();
        } : null}
        startImmediately={guide && everStarted}
        onOutcome={reportOutcome}
        onReResolve={active?.playable ? ({ reason }) => {
          if (reason !== 'manual' && activePlayback?.streams?.some(source => source.feedback)) return false;
          return loadStreams();
        } : null}
      />
    </div>
  );
  const info = (
    <div className="tv__info">
      <div className="tv__identity">
        <span className="tv__logo">
          {!active && loadingCatalog
            ? <span className="tv__sk tv__sk--logo" aria-hidden="true" />
            : <ChannelMark channel={active} size={46} />}
        </span>
        <div className="tv__text">
          {active ? <span className="tv__live">
            <i aria-hidden="true" />
            {t('tv.nowPlaying')}
          </span> : null}
          <h1 className="tv__name">{active?.name ?? t('tv.title')}</h1>
          {!active && loadingCatalog
            ? <span className="tv__sk tv__sk--meta" aria-hidden="true" />
            : null}
          <p className="tv__meta">{[category?.label, ...(active?.tags ?? [])].filter(Boolean).join(' · ')}</p>
        </div>
      </div>

      <div className="tv__actions">
        {activePlayback?.watchUrl ? (
          <a className="btn btn--ghost" href={activePlayback.watchUrl} target="_blank" rel="noopener noreferrer">
            <ExternalLink size={15} aria-hidden="true" />
            {t('tv.watchOnTvPlus')}
          </a>
        ) : null}
        <div className="tv__room-action" ref={setRoomAction} />
        <div className="tv__pair">
          {shareUrl ? <ShareMenu variant="button" url={shareUrl} title={active?.name || 'Kinora'} /> : null}
          {active ? (
            <button
              type="button"
              className="btn btn--ghost tv__favorite"
              aria-pressed={favorites.has(active.id)}
              title={t(favorites.has(active.id) ? 'tv.favoriteRemove' : 'tv.favoriteAdd')}
              onClick={() => (userId
                ? setFavorite(active, !favorites.has(active.id))
                : requestLogin('', () => favoriteAfterLogin(active)))}
            >
              <Heart size={15} fill={favorites.has(active.id) ? 'currentColor' : 'none'} aria-hidden="true" />
              <span>{t(favorites.has(active.id) ? 'tv.favorited' : 'tv.favorites')}</span>
            </button>
          ) : null}
        </div>
        {favorites.failed ? <p className="tv__favorite-error" role="alert">{t('tv.favoriteError')}</p> : null}
      </div>
    </div>
  );
  const chat = (
    <div className="tv__chat" ref={setChatBox}>
      {active ? (
        <ChatPanel
          key={active.id}
          room={`tv:${active.id}`}
          kind="tv"
          refId={active.id}
          title={active.name}
          base={channelPath(active)}
          compact
          gate
          gateTarget={roomAction}
        />
      ) : null}
    </div>
  );
  const extras = (
    <>
      {active?.playable && (active.id === 'senal-colombia' || active.id.startsWith('en-mjh-')) ? (
        <TvChannelGuide key={active.id} channelId={active.id} />
      ) : null}

      {!active?.playable && !loadingCatalog ? (
        <div className="tv__notice" role="status">
          <strong>{t('tv.noSignalTitle')}</strong>
          <p>{t('tv.noSignalText')}</p>
        </div>
      ) : null}
    </>
  );

  if (guide) {
    return (
      <main className="tv view tv--remote">
        <div className="tv__wash" aria-hidden="true" />
        <div className="shell tv__inner tv__inner--remote">
          <section className={`tv__stage${roomOpen ? ' tv__stage--room' : ''}`}>
            {screen}
            <div className="tv__stage-side">
              {info}
              {everStarted && !roomOpen && verse ? (
                <p className="tv__verse" lang="es">
                  <span>“{verse.text}”</span>
                  <cite>— {verse.ref}</cite>
                </p>
              ) : null}
              {/* Con la sala abierta el chat necesita el espacio. */}
              {!roomOpen && !lowScreen ? (
                tallScreen ? (
                  <AdPanel key="square" className="tv__side-ad tv__side-ad--square" creative={AD_CREATIVES.square}
                    fallbacks={[AD_CREATIVES.mobile]} label={t('ads.label')} />
                ) : (
                  <AdPanel key="strip" className="tv__side-ad" creative={AD_CREATIVES.mobile} label={t('ads.label')} />
                )
              ) : null}
              {chat}
            </div>
          </section>

          <section className="tv__guide" aria-label={t('tv.categories')}>
            <header className="tv__guide-head">
              <div className="tv__guide-title">
                <span className="eyebrow">{t('tv.eyebrow')}</span>
                <h2>{t('tv.menuTitle')}</h2>
                {countLine(guideTotal || channelCount)}
              </div>
              <div className="tv__guide-filters">
                {searchBox}
                {languageButtons}
                {countrySelect}
              </div>
            </header>
            {catalogStatus}
            {loadingCatalog && !onFavorites ? <ChannelsSkeleton /> : null}
            {guideGroups.length || onFavorites || (!loadingCatalog && favoriteMatches.length) ? (
              <div className="tv__chips" role="group" aria-label={t('tv.categories')}>
                <button type="button" aria-pressed={!guideSelected} onClick={() => pickGuideCategory('')}>
                  {t('common.all')} <small>{guideTotal}</small>
                </button>
                <button
                  type="button"
                  aria-pressed={onFavorites}
                  data-tv-focus-key={`tv-cat-${FAVORITES}`}
                  onClick={() => (userId
                    ? pickGuideCategory(FAVORITES)
                    : requestLogin('', () => pickGuideCategory(FAVORITES)))}
                >
                  <Heart size={14} fill={onFavorites ? 'currentColor' : 'none'} aria-hidden="true" />
                  {t('tv.favorites')} {userId ? <small>{favoriteMatches.length}</small> : null}
                </button>
                {guideGroups.map(entry => (
                  <button
                    key={entry.id}
                    type="button"
                    aria-pressed={guideSelected === entry.id}
                    data-tv-focus-key={`tv-cat-${entry.id}`}
                    onClick={() => pickGuideCategory(entry.id)}
                  >
                    {entry.label} <small>{entry.channels.length}</small>
                  </button>
                ))}
              </div>
            ) : !loadingCatalog && !catalogError ? (
              <p className="tv__catalog-status" role="status">{t('tv.noChannelsFound')}</p>
            ) : null}
            {onFavorites && !favoriteMatches.length ? (
              <p className="tv__catalog-status" role="status">
                {t(favorites.channels.length ? 'tv.noChannelsFound' : 'tv.favoritesEmpty')}
              </p>
            ) : null}
            <ul className="tv__grid">
              {guideVisible.map(channel => (
                <li key={channel.id}>
                  <button
                    type="button"
                    className="tv__card"
                    aria-current={channel.id === active?.id ? 'true' : undefined}
                    data-tv-focus-key={`tv-ch-${channel.id}`}
                    onClick={() => pickChannel(channel)}
                  >
                    <ChannelMark channel={channel} size={40} />
                    <span className="tv__card-name">{channel.name}</span>
                  </button>
                </li>
              ))}
            </ul>
            {guideMatches.length > guideVisible.length ? (
              <button type="button" className="tv__grid-more" onClick={() => setGuideLimit(limit => limit + GUIDE_PAGE_SIZE)}>
                <Plus size={17} aria-hidden="true" />
                {t('browse.loadMore')} <small>{guideMatches.length - guideVisible.length}</small>
              </button>
            ) : null}
          </section>

          <section className="tv__extras">
            {extras}
          </section>
          <ResponsiveBanner className="tv__bottom-ad" />
        </div>
      </main>
    );
  }

  return (
    <main className="tv view">
      <div className="tv__wash" aria-hidden="true" />

      <div className="shell tv__inner">
        <aside className="tv__side" aria-label={t('tv.categories')}>
          <header className="tv__side-head">
            <span className="eyebrow">{t('tv.eyebrow')}</span>
            <h2>{t('tv.menuTitle')}</h2>
            {countLine(channelCount)}
            {languageButtons}
            {countrySelect}
            {searchBox}
            {catalogStatus}
          </header>

          <div className="tv__menu-wrap" ref={menuRef}>
            {loadingCatalog ? <ChannelsSkeleton rows /> : null}
            {!menuItems.length && !loadingCatalog && !catalogError ? <p className="tv__catalog-status" role="status">{t('tv.noChannelsFound')}</p> : null}
            {menuItems.length ? <BranchedMenu
              key={`${language}-${countryFilter}-${category?.id ?? ''}-${term}-${favoritesInMenu}`}
              items={menuItems}
              defaultOpen={favoritesInMenu ? [0, openIndex] : openIndex}
              active={active?.id ?? ''}
              onSelect={value => {
                const channel = channels.find(entry => entry.id === value)
                  ?? favorites.channels.find(entry => entry.id === value);
                if (channel) pickChannel(channel);
              }}
              color="#e6eeff"
              accentColor="#7cc4ff"
              lineColor="rgba(126, 168, 255, 0.26)"
              width={280}
              rowHeight={34}
              indent={44}
              radius={10}
              lineWidth={1.4}
              fontSize={13.5}
              drawDuration={420}
              foldDuration={280}
              className="tv__menu"
            /> : null}
          </div>
          <OverlayThumb target={menuRef} />

        </aside>

        <section className="tv__main">
          <div className="tv__main-scroll" ref={mainRef}>
            {screen}

            {info}

            {chat}
            {extras}
            <ResponsiveBanner className="tv__bottom-ad" />
          </div>
          <OverlayThumb target={mainRef} />
        </section>
      </div>
    </main>
  );
}
