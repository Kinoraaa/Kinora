import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import TopBar from './components/TopBar';
import SearchStage from './components/SearchStage';
import BrowseView from './components/BrowseView';
import TitleView from './components/TitleView';
import RoomModal from './components/RoomModal';
import RestrictedView from './components/RestrictedView';
import NotFoundView from './components/NotFoundView';
import OverlayScrollbar from './components/OverlayScrollbar';
import CookieBanner from './components/CookieBanner';
import Footer from './components/Footer';
import { APP_DOWNLOADS_OPEN, downloadsPath, isDownloadsPath } from './lib/appDownloads';
import { FEEDBACK_OPEN, NAVIGATE_EVENT, internalPath } from './lib/announcements';
import ProfileHost from './components/ProfileHost';
import FriendsHost from './components/FriendsHost';
import SiteGate from './components/SiteGate';
import TvRemoteHost from './components/TvRemoteHost';
import AchievementUnlock from './components/AchievementUnlock';
import { resolveLocale, useT, useI18n } from './i18n';
import { embeddedTitle } from './lib/pageTitle';
import { useRouteSeo } from './lib/seo';
import { normalizeAudioLang, streamLangFor } from './lib/audioLangs';
import { shelvesWithout } from './lib/catalogCache';
import { api, audioFilter, mediaKey, metadataLocale, primePlaybackVerification } from './lib/media';
import { listHistory, listContinueWatching, saveProgress, clearHistory, getProgress } from './lib/history';
import { clearWatched, syncWatched, waitForWatchedSync } from './lib/profile';
import AdPanel, { ResponsiveBanner } from './components/AdPanel';
import { AD_CREATIVES, useMediaQuery } from './lib/ads';
import { requestLogin, useAuth } from './lib/auth';
import { useSettings } from './lib/settings';
import { tmdbSize } from './lib/tmdbImage';
import { useTvMode } from './lib/tvMode';
import { useTvNavigation } from './lib/tvNavigation';
import { isRestrictedTitle } from './lib/parental';
import { mediaOf, parsePath, pathFor, slugify } from './lib/routes';
import { useSteadySuggestions } from './lib/homeSuggestions';
import { channelSlug } from './lib/tv';
import './App.css';
import { isUpcoming } from './lib/release';

const SAVED_KEY = 'kinora:mi-lista';
const SMART_KEY = 'kinora:modo-inteligente';
const SagaView = lazy(() => import('./components/SagaView'));
// Vistas pesadas (reproductor, hls.js, chat, TV): fuera del bundle inicial.
const loadWatchView = () => import('./components/WatchView');
const WatchView = lazy(loadWatchView);
const MoviesView = lazy(() => import('./components/MoviesView'));
const TvView = lazy(() => import('./components/TvView'));
const HistoryView = lazy(() => import('./components/HistoryView'));
const EventsView = lazy(() => import('./components/EventsView'));
const EventRoom = lazy(() => import('./components/EventRoom'));
const DownloadPanel = lazy(() => import('./components/DownloadPanel'));
const FeedbackPanel = lazy(() => import('./components/FeedbackPanel'));

// Filtros del listado de Películas / Series: se reinician al volver a entrar.
const EMPTY_COLLECTION_FILTERS = {
  category: 'popular',
  genre: '',
  year: '',
  rating: '',
  sort: 'popularity',
  lang: ''
};
const cacheKey = item => `${mediaKey(item)}|${audioFilter(item)}__${metadataLocale()}`;
const catalogRequest = (filters, cursor) => ({ ...filters, batch: 1, cursor });
const appendResults = (current, incoming) => {
  const seen = new Set(current.map(mediaKey));
  return [...current, ...incoming.filter(item => {
    const key = mediaKey(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  })];
};

const EMPTY_LIST = [];

const readSaved = () => {
  try {
    if (typeof window === 'undefined') return [];
    const raw = window.localStorage.getItem(SAVED_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter(item => item && item.id) : [];
  } catch {
    return [];
  }
};

// Fondo de la app: la imagen del titulo abierto entra y sale con un fundido
// cruzado para que el cambio entre la portada y la ficha no sea brusco.
function AppBackdrop({ art }) {
  const [layer, setLayer] = useState(() => ({ url: art, token: 0, leaving: false }));

  useEffect(() => {
    if (art) {
      setLayer(current => (current.url === art ? current : { url: art, token: current.token + 1, leaving: false }));
      return;
    }
    setLayer(current => (current.url ? { ...current, leaving: true } : current));
  }, [art]);

  useEffect(() => {
    if (!layer.leaving) return undefined;
    const timer = window.setTimeout(() => setLayer(current => ({ ...current, url: null })), 760);
    return () => window.clearTimeout(timer);
  }, [layer.leaving, layer.token]);

  return (
    <div className="app__bg" aria-hidden="true">
      <div className="app__gradient" />
      {layer.url ? (
        <div
          key={layer.token}
          className={`app__art${layer.leaving ? ' app__art--out' : ''}`}
          style={{ backgroundImage: `url(${layer.url})` }}
        />
      ) : null}
      <div className="app__vignette" />
    </div>
  );
}

export default function App() {
  const t = useT();
  const { user } = useAuth();
  const [downloadOpen, setDownloadOpen] = useState(() => isDownloadsPath(globalThis.location?.pathname));
  const closeDownloads = useCallback(() => setDownloadOpen(false), []);
  const [feedbackOpen, setFeedbackOpen] = useState(false);

  useEffect(() => {
    const openDownloads = () => setDownloadOpen(true);
    window.addEventListener(APP_DOWNLOADS_OPEN, openDownloads);
    return () => window.removeEventListener(APP_DOWNLOADS_OPEN, openDownloads);
  }, []);

  useEffect(() => {
    syncWatched(user?.id, listHistory(user?.id));
  }, [user?.id]);
  const { settings, save: saveSettings } = useSettings();
  const wide = useMediaQuery('(min-width: 720px)');
  const { setLocale, locale } = useI18n();

  // Con el panel abierto la dirección es la de compartir; al cerrarlo vuelve la de la pantalla.
  useEffect(() => {
    if (!downloadOpen) return undefined;
    const { pathname, search } = window.location;
    const before = isDownloadsPath(pathname) ? '/' : `${pathname}${search}`;
    const show = path => {
      try {
        window.history.replaceState({ path }, '', path);
      } catch {
        /* historial bloqueado: el panel se abre igual */
      }
    };
    show(downloadsPath(locale));
    return () => { if (isDownloadsPath(window.location.pathname)) show(before); };
  }, [downloadOpen, locale]);

  const [home, setHome] = useState(null);
  const [homeLoading, setHomeLoading] = useState(true);

  const [route, setRoute] = useState(() =>
    typeof window === 'undefined' ? { name: 'home' } : parsePath(window.location.pathname, window.location.search, t)
  );
  useEffect(() => {
    if (!user?.id || route.name !== 'home') return undefined;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      primePlaybackVerification(controller.signal).catch(() => {});
    }, 650);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [user?.id, route.name]);
  const routeRef = useRef(route);
  const [stack, setStack] = useState([]);
  const stackRef = useRef(stack);
  const tRef = useRef(t);
  const collectionToken = useRef(0);
  const activeSearchRef = useRef(null);

  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(readSaved);
  const [historyTick, setHistoryTick] = useState(0);
  const lastWatchedTitle = useRef(null);
  const [personalSuggestions, setPersonalSuggestions] = useState(null);
  const [dubLang, setDubLang] = useState(() => {
    try {
      return localStorage.getItem('kinora_dub_lang') || 'es-MX';
    } catch {
      return 'es-MX';
    }
  });

  // La preferencia guardada de reproducción manda al abrir la cuenta.
  useEffect(() => {
    if (!settings.audio_lang) return;
    setDubLang(normalizeAudioLang(settings.audio_lang));
  }, [settings.audio_lang]);

  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [detailNonce, setDetailNonce] = useState(0);

  const [related, setRelated] = useState([]);
  const [relatedLoading, setRelatedLoading] = useState(false);
  const [titleShelves, setTitleShelves] = useState([]);
  const [roomModal, setRoomModal] = useState({ open: false, item: null, season: null, episode: null });
  const [activeRoom, setActiveRoom] = useState(null);

  const [shelvesLoading, setShelvesLoading] = useState(false);

  const searchAbort = useRef(null);
  const [smart, setSmart] = useState(() => {
    try {
      return localStorage.getItem(SMART_KEY) === '1';
    } catch {
      return false;
    }
  });
  const changeSmart = useCallback(on => {
    setSmart(on);
    try {
      localStorage.setItem(SMART_KEY, on ? '1' : '0');
    } catch {}
  }, []);
  const detailToken = useRef(0);
  const relatedToken = useRef(0);
  const detailCache = useRef(new Map());
  const relatedCache = useRef(new Map());
  const shelvesCache = useRef(new Map());
  const shelvesToken = useRef(0);

  useEffect(() => {
    routeRef.current = route;
  }, [route]);

  useEffect(() => {
    stackRef.current = stack;
  }, [stack]);

  useEffect(() => {
    tRef.current = t;
  }, [t]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SAVED_KEY, JSON.stringify(saved));
    } catch {
      // Sin almacenamiento disponible: la lista sigue viva en memoria.
    }
  }, [saved]);

  // Catalogo de TMDB: alimenta las sugerencias de la portada y "Sorprendeme".
  // Al cambiar el modo seguro se vuelve a pedir: el servidor ya filtra las
  // filas, pero las que están en memoria son de antes del cambio.
  const parentalOn = Boolean(settings.parental);
  useEffect(() => {
    const controller = new AbortController();
    setHome(null);
    setHomeLoading(true);
    api('/api/home', {}, controller.signal)
      .then(data => setHome(data))
      .catch(() => {})
      .finally(() => {
        if (!controller.signal.aborted) setHomeLoading(false);
      });
    return () => controller.abort();
  }, [parentalOn]);

  const recommendationScope = user?.id
    ? JSON.stringify([user.id, locale, dubLang, Boolean(settings.parental), historyTick])
    : null;

  useEffect(() => {
    if (route.name !== 'watch') lastWatchedTitle.current = null;
  }, [route.name]);

  useEffect(() => {
    if (route.name !== 'home' || !recommendationScope) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    Promise.resolve(waitForWatchedSync(user.id))
      .then(() => {
        if (!signal.aborted) return api('/api/home/recommendations', {}, signal);
      })
      .then(data => {
        if (!signal.aborted) setPersonalSuggestions({ scope: recommendationScope, items: data.items ?? [] });
      })
      .catch(() => {
        if (!signal.aborted) setPersonalSuggestions({ scope: recommendationScope, items: [] });
      });
    return () => controller.abort();
  }, [recommendationScope, route.name, user?.id]);

  // Ficha y relacionados del título abierto (con cache en memoria).
  const activeItem = route.name === 'title' || route.name === 'watch' ? route.item : null;

  useEffect(() => {
    if (!activeItem) return undefined;
    const key = cacheKey(activeItem);
    const token = ++detailToken.current;
    const relToken = ++relatedToken.current;
    const cached = detailCache.current.get(key);
    const cachedRelated = relatedCache.current.get(key);
    const audio = audioFilter(activeItem);

    setDetailError('');
    setRelated(cachedRelated ?? []);
    setRelatedLoading(!cachedRelated);

    if (cached) {
      setDetail(cached);
      setDetailLoading(false);
    } else {
      setDetail(null);
      setDetailLoading(true);
      api('/api/detail', { id: activeItem.id, media: activeItem.media, audio })
        .then(data => {
          if (token !== detailToken.current) return;
          detailCache.current.set(key, data);
          setDetail(data);
        })
        .catch(error => {
          if (token === detailToken.current && error.name !== 'AbortError') setDetailError(error.message);
        })
        .finally(() => {
          if (token === detailToken.current) setDetailLoading(false);
        });
    }

    if (!cachedRelated) {
      api('/api/related', { id: activeItem.id, media: activeItem.media, audio })
        .then(data => {
          if (relToken !== relatedToken.current) return;
          const items = data?.items ?? [];
          relatedCache.current.set(key, items);
          setRelated(items);
        })
        .catch(() => {
          if (relToken === relatedToken.current) setRelated([]);
        })
        .finally(() => {
          if (relToken === relatedToken.current) setRelatedLoading(false);
        });
    }

    return undefined;
  }, [activeItem, detailNonce]);

  const scrollTop = () => window.scrollTo({ top: 0, behavior: 'smooth' });

  // La URL acompaña a la pantalla sin recargar: pushState mantiene vivo el flujo
  // (ficha, reproductor, vuelta atrás) y un refresco cae en la misma vista.

  useEffect(() => {
    if (!activeItem) return undefined;
    // Las filas son las mismas en todas las fichas de películas (o de series): se
    // piden una vez y aquí solo se quita el título abierto.
    const media = activeItem.media || 'movie';
    const audio = audioFilter(activeItem);
    const key = `${media}|${audio}|${metadataLocale()}|${parentalOn}`;
    const show = shelves => setTitleShelves(shelvesWithout(shelves, activeItem.id));
    const token = ++shelvesToken.current;
    const cached = shelvesCache.current.get(key);
    if (cached) {
      show(cached);
      setShelvesLoading(false);
      return undefined;
    }
    setShelvesLoading(true);
    api('/api/title_shelves', { media, audio })
      .then(data => {
        if (token !== shelvesToken.current) return;
        const shelves = data?.shelves || [];
        shelvesCache.current.set(key, shelves);
        show(shelves);
      })
      .catch(() => {
        if (token === shelvesToken.current) setTitleShelves([]);
      })
      .finally(() => {
        if (token === shelvesToken.current) setShelvesLoading(false);
      });
    return undefined;
  }, [activeItem, dubLang, parentalOn]);

  const writeUrl = useCallback((next, options = {}) => {
    if (typeof window === 'undefined') return;
    if (next?.name === 'title' && !next.item) return;
    const path = pathFor(next, tRef.current);
    const current = `${window.location.pathname}${window.location.search}`;
    if (path === current) return;
    try {
      if (options.replace) window.history.replaceState({ path }, '', path);
      else window.history.pushState({ path }, '', path);
    } catch {
      /* historial bloqueado: la app sigue funcionando */
    }
  }, []);

  const applyRoute = useCallback(
    (next, options = {}) => {
      routeRef.current = next;
      setRoute(next);
      writeUrl(next, options);
      if (options.scroll !== false) scrollTop();
    },
    [writeUrl]
  );

  const go = useCallback(
    next => {
      const current = routeRef.current;
      if (!(current.name === 'search' && next.name === 'search')) {
        setStack(list => [...list, current]);
      }
      applyRoute(next);
    },
    [applyRoute]
  );

  const openHome = useCallback(
    (options = {}) => {
      setStack([]);
      applyRoute({ name: 'home' }, options);
    },
    [applyRoute]
  );

  const back = () => {
    if (!stackRef.current.length) {
      setStack([]);
      applyRoute({ name: 'home' }, { replace: true });
      return;
    }
    // El historial ya tiene la pantalla anterior: popstate restaura su estado.
    window.history.back();
  };

  const openTitle = item => go({ name: 'title', item });
  const openSagas = (slug = '', filter) => go({ name: 'sagas', slug, filter });
  const changeSagaRoute = updates => applyRoute({ ...routeRef.current, ...updates }, { replace: true, scroll: false });

  // Entrar a sala privada /sala/:id (una vez; replace para no bucles)
  const roomJoinKey = useRef('');
  useEffect(() => {
    if (route.name !== 'room') return undefined;
    const token = route.token || '';
    const roomId = route.roomId || '';
    const key = `${roomId}|${token}`;
    if (!token) {
      setActiveRoom({ error: 'missing_token' });
      return undefined;
    }
    if (roomJoinKey.current === key) return undefined;
    roomJoinKey.current = key;
    let cancelled = false;
    (async () => {
      try {
        const q = new URLSearchParams({ s: token, id: roomId });
        if (route.exp) q.set('e', String(route.exp));
        const res = await fetch(`/api/room?${q}`);
        const data = await res.json();
        if (cancelled) return;
        if (!res.ok || !data.ok) {
          setActiveRoom({ error: data.error || 'invalid' });
          return;
        }
        setActiveRoom(data);
        const w = data.watch || {};
        const media = w.media === 'tv' ? 'tv' : 'movie';
        let item = {
          id: String(w.id),
          media,
          title: w.title || 'Kinora',
          kind: media === 'tv' ? 'tv' : 'movie'
        };
        try {
          const det = await api('/api/detail', { id: w.id, media, audio: 'all' });
          if (det && (det.id || det.title)) {
            item = {
              ...item,
              id: String(det.id || w.id),
              title: det.title || item.title,
              poster: det.poster,
              backdrop: det.backdrop,
              rating: det.rating,
              year: det.year,
              media,
              kind: media === 'tv' ? 'tv' : 'movie'
            };
          }
        } catch {
          /* item mínimo */
        }
        if (cancelled) return;
        applyRoute(
          {
            name: 'watch',
            item,
            season: w.season || null,
            episode: w.episode || null,
            room: data
          },
          { replace: true }
        );
      } catch (err) {
        if (!cancelled) setActiveRoom({ error: String(err.message || err) });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [route.name, route.roomId, route.token, route.exp, applyRoute]);

  const openRoomModal = (item, opts = {}) => {
    setRoomModal({
      open: true,
      item,
      season: opts.season ?? null,
      episode: opts.episode ?? null
    });
  };

  const closeRoomModal = () => setRoomModal({ open: false, item: null, season: null, episode: null });

  const openWatch = (item, options = {}) =>
    go({
      name: 'watch',
      item,
      season: options.season ?? null,
      episode: options.episode ?? null
    });

  /** Pasa a otro título sin salir del reproductor: como cambiar de episodio, no suma pasos al «atrás». */
  const swapWatch = async item => {
    const from = routeRef.current;
    const key = cacheKey(item);
    if (!detailCache.current.has(key)) {
      try {
        detailCache.current.set(key, await api('/api/detail', { id: item.id, media: item.media, audio: audioFilter(item) }));
      } catch {
        // La pantalla de reproducción lo vuelve a pedir y muestra el error.
      }
    }
    if (routeRef.current !== from) return;
    // Con la ficha ya puesta no se asoma la pantalla de carga entre un título y otro.
    const ready = detailCache.current.get(key);
    if (ready) setDetail(ready);
    applyRoute({ name: 'watch', item, season: null, episode: null, room: from.room }, { replace: true });
  };

  /** Retoma una entrada del historial donde se quedó. */
  const openEntry = entry =>
    openWatch(
      {
        id: entry.id,
        media: entry.media,
        kind: entry.kind || entry.media,
        title: entry.title,
        poster: entry.poster,
        backdrop: entry.backdrop,
        year: entry.year
      },
      entry.media === 'tv' ? { season: entry.season, episode: entry.episode } : {}
    );

  const stopSearch = () => {
    searchAbort.current?.abort();
    searchAbort.current = null;
    setBusy(false);
    setRoute(current => (current.name === 'search' ? { ...current, loading: false } : current));
  };

  const runSearch = useCallback(
    async (text, options = {}, meta = {}) => {
      const query = (text ?? '').trim();
      if (!query) return;

      searchAbort.current?.abort();
      const controller = new AbortController();
      searchAbort.current = controller;

      if (options.lang?.key) setDubLang(options.lang.key);
      const filters = {
        type: options.model?.key ?? 'all',
        audio: options.audio?.key ?? 'all',
        ...options.filters
      };
      const smartMode = Boolean(options.smart);
      const next = {
        name: 'search',
        query,
        filters,
        smart: smartMode,
        ai: null,
        items: [],
        cursor: null,
        parentalFiltered: false,
        loading: true,
        more: false,
        error: ''
      };

      const current = routeRef.current;
      if (!meta.fromUrl && !(current.name === 'search' && current.query === query && Boolean(current.smart) === smartMode)) {
        setStack(list => [...list, current]);
      }
      activeSearchRef.current = next;
      applyRoute(next, { replace: Boolean(meta.fromUrl || meta.refine), scroll: !meta.refine });
      setBusy(true);

      try {
        const data = await api(
          smartMode ? '/api/smart-search' : '/api/search',
          smartMode ? { q: query, type: filters.type, audio: filters.audio } : { q: query, ...catalogRequest(filters) },
          controller.signal
        );
        if (controller.signal.aborted) return;
        setRoute(currentRoute =>
          currentRoute.name === 'search' && currentRoute.query === query && currentRoute.filters === filters
            ? {
                ...currentRoute,
                items: data.results ?? [],
                cursor: data.next_cursor ?? null,
                ai: smartMode ? { ok: Boolean(data.ai), message: data.message || '', refine: data.refine ?? [] } : null,
                parentalFiltered: Boolean(data.parental_filtered),
                loading: false
              }
            : currentRoute
        );
      } catch (error) {
        if (controller.signal.aborted) return;
        setRoute(currentRoute =>
          currentRoute.name === 'search' && currentRoute.query === query && currentRoute.filters === filters
            ? { ...currentRoute, loading: false, error: error.message }
            : currentRoute
        );
      } finally {
        if (searchAbort.current === controller) setBusy(false);
      }
    },
    [applyRoute]
  );

  const loadMoreSearch = async () => {
    const active = routeRef.current;
    if (active.name !== 'search' || active.loading || active.more || !active.cursor) return;
    const matches = current => current.name === 'search' && current.query === active.query &&
      current.filters === active.filters && current.cursor === active.cursor;
    setRoute({ ...active, more: true });
    try {
      const data = await api('/api/search', {
        q: active.query,
        ...catalogRequest(active.filters, active.cursor)
      });
      setRoute(current =>
        matches(current)
          ? {
              ...current,
              items: appendResults(current.items, data.results ?? []),
              cursor: data.next_cursor ?? null,
              parentalFiltered: current.parentalFiltered || Boolean(data.parental_filtered),
              more: false
            }
          : current
      );
    } catch (error) {
      setRoute(current => (matches(current) ? { ...current, more: false, error: error.message } : current));
    }
  };

  const collectionState = media => ({
    name: 'collection',
    media,
    category: 'popular',
    filters: { ...EMPTY_COLLECTION_FILTERS },
    title: t(media === 'tv' ? 'home.series' : 'home.movies'),
    subtitle: t('browse.popular'),
    items: [],
    cursor: null,
    loading: true,
    more: false,
    error: ''
  });

  // La carga vive en un efecto para que una URL abierta directamente
  // (/peliculas, /series) tambien se rellene igual que si se hubiera pulsado.
  const openBrowse = media => go(collectionState(media));

  // TV en vivo: el canal elegido se refleja en la URL sin apilar historial.
  const openTv = useCallback(() => go({ name: 'tv' }), [go]);

  const selectTvChannel = useCallback(
    channel => {
      const next = { name: 'tv', slug: channelSlug(channel) };
      routeRef.current = next;
      setRoute(next);
      writeUrl(next, { replace: true });
    },
    [writeUrl]
  );

  useEffect(() => {
    if (route.name !== 'collection' || !route.media || !route.loading) return undefined;
    const token = ++collectionToken.current;
    const media = route.media;
    const filters = route.filters ?? EMPTY_COLLECTION_FILTERS;
    api('/api/browse', {
      media,
      ...catalogRequest(filters),
      category: filters.category ?? route.category ?? 'popular'
    })
      .then(data => {
        if (token !== collectionToken.current) return;
        setRoute(current =>
          current.name === 'collection' && current.media === media
            ? {
                ...current,
                items: data.items ?? [],
                cursor: data.next_cursor ?? null,
                loading: false
              }
            : current
        );
      })
      .catch(error => {
        if (token !== collectionToken.current) return;
        setRoute(current =>
          current.name === 'collection' && current.media === media
            ? { ...current, loading: false, error: error.message }
            : current
        );
      });
    return undefined;
  }, [route.name, route.media, route.loading, route.category, route.filters]);

  // Activar o desactivar el modo seguro invalida la rejilla que ya está en
  // pantalla: sin esto se quedaban las fichas de terror cargadas antes.
  const parentalRef = useRef(Boolean(settings.parental));
  useEffect(() => {
    const now = Boolean(settings.parental);
    if (parentalRef.current === now) return;
    parentalRef.current = now;
    const currentRoute = routeRef.current;
    if (currentRoute.name === 'search') {
      runSearch(currentRoute.query, { filters: currentRoute.filters, smart: currentRoute.smart }, { refine: true });
      return;
    }
    setRoute(current =>
      current.name === 'collection'
        ? { ...current, items: [], cursor: null, error: '', loading: true }
        : current
    );
  }, [settings.parental, runSearch]);

  // Cambiar cualquier filtro vuelve a la página 1 y deja la rejilla en carga.
  const changeCollectionFilters = useCallback(filters => {
    setRoute(current =>
      current.name === 'collection'
        ? {
            ...current,
            filters: { ...EMPTY_COLLECTION_FILTERS, ...filters },
            items: [],
            cursor: null,
            error: '',
            loading: true
          }
        : current
    );
  }, []);

  const loadMoreCollection = async () => {
    const active = routeRef.current;
    if (
      active.name !== 'collection' ||
      !active.media ||
      active.more ||
      active.loading ||
      !active.cursor
    ) {
      return;
    }
    setRoute({ ...active, more: true });
    try {
      const filters = active.filters ?? EMPTY_COLLECTION_FILTERS;
      const data = await api('/api/browse', {
        media: active.media,
        ...catalogRequest(filters, active.cursor),
        category: filters.category ?? active.category ?? 'popular'
      });
      setRoute(current =>
        current.name === 'collection' && current.media === active.media &&
        current.filters === active.filters && current.cursor === active.cursor
          ? {
              ...current,
              items: appendResults(current.items, data.items ?? []),
              cursor: data.next_cursor ?? null,
              more: false
            }
          : current
      );
    } catch (error) {
      setRoute(current =>
        current.name === 'collection' && current.media === active.media &&
          current.filters === active.filters && current.cursor === active.cursor
          ? { ...current, more: false, error: error.message } : current
      );
    }
  };

  const openHistory = useCallback(() => {
    if (!user?.id) {
      console.warn('[history] requiere sesión');
      return;
    }
    go({ name: 'history' });
  }, [user?.id, go]);

  const openList = () => {
    const show = () => go({
      name: 'list',
      title: t('nav.list'),
      subtitle: t('browse.emptyText'),
      items: [],
      page: 1,
      totalPages: 1,
      loading: false,
      more: false,
      error: ''
    });
    if (user) show();
    else requestLogin('list', show);
  };

  // Atrás/adelante del navegador: se restaura la pantalla anterior tal cual.
  useEffect(() => {
    const onPop = () => {
      setDownloadOpen(isDownloadsPath(window.location.pathname));
      const pending = stackRef.current;
      if (pending.length) {
        const previous = pending[pending.length - 1];
        setStack(pending.slice(0, -1));
        routeRef.current = previous;
        setRoute(previous);
        scrollTop();
        return;
      }
      const parsed = parsePath(window.location.pathname, window.location.search, tRef.current);
      routeRef.current = parsed;
      setRoute(parsed);
      scrollTop();
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  // Enlaces internos (anuncios): misma pantalla que abrir la URL, sin recargar.
  useEffect(() => {
    const onNavigate = event => {
      const path = internalPath(event.detail?.path);
      if (!path) return;
      const url = new URL(path, window.location.origin);
      const target = `${url.pathname}${url.search}`;
      if (isDownloadsPath(url.pathname)) {
        setDownloadOpen(true);
        return;
      }
      if (target === `${window.location.pathname}${window.location.search}`) {
        scrollTop();
        return;
      }
      const parsed = parsePath(url.pathname, url.search, tRef.current);
      setStack(list => [...list, routeRef.current]);
      try {
        window.history.pushState({ path: target }, '', target);
      } catch {
        /* historial bloqueado: la pantalla cambia igual */
      }
      routeRef.current = parsed;
      setRoute(parsed);
      scrollTop();
    };
    const onFeedback = () => (user ? setFeedbackOpen(true) : window.dispatchEvent(new Event('kinora:login')));
    window.addEventListener(NAVIGATE_EVENT, onNavigate);
    window.addEventListener(FEEDBACK_OPEN, onFeedback);
    return () => {
      window.removeEventListener(NAVIGATE_EVENT, onNavigate);
      window.removeEventListener(FEEDBACK_OPEN, onFeedback);
    };
  }, [user]);

  // Al cambiar de idioma, la categoría del enlace se adapta (peliculas → movies).
  useEffect(() => {
    const active = routeRef.current;
    if (active.name === 'collection' && active.media) {
      setRoute(current =>
        current.name === 'collection'
          ? {
              ...current,
              title: t(current.media === 'tv' ? 'home.series' : 'home.movies'),
              subtitle: t('browse.popular')
            }
          : current
      );
    }
    if (typeof window === 'undefined') return;
    if (isDownloadsPath(window.location.pathname)) return;
    if (active.name === 'title' && !active.item) return;
    const path = pathFor(active, t);
    const currentPath = `${window.location.pathname}${window.location.search}`;
    if (path !== currentPath) {
      try {
        window.history.replaceState({ path }, '', path);
      } catch {
        /* historial bloqueado */
      }
    }
  }, [t]);

  // URL de ficha (/series/one-punch-man): se resuelve el título y se abre igual
  // que desde una tarjeta, sin recargar la página.
  useEffect(() => {
    if (route.name !== 'title' || route.item) return undefined;
    const slug = route.slug;
    const media = route.media === 'tv' ? 'tv' : 'movie';
    const words = slug.replace(/[-_.]+/g, ' ').trim();
    if (!words) {
      applyRoute({ name: 'home' }, { replace: true });
      return undefined;
    }
    let cancelled = false;
    const open = item => {
      const next = { name: 'title', item };
      routeRef.current = next;
      setRoute(next);
      writeUrl(next, { replace: true });
    };
    api('/api/search', { q: words, type: media, audio: 'all', page: 1, mode: 'title' })
      .then(data => {
        if (cancelled) return;
        const results = data?.results ?? [];
        const match =
          (route.tmdbId && results.find(entry => entry.id === route.tmdbId && mediaOf(entry) === media)) ||
          results.find(entry => slugify(entry.title) === slug && mediaOf(entry) === media) ||
          results.find(entry => slugify(entry.title) === slug) ||
          results[0];
        if (!match) {
          runSearch(words, { model: { key: media }, audio: { key: 'all' } }, { fromUrl: true });
          return;
        }
        open(match);
      })
      .catch(() => {
        if (cancelled) return;
        const known = embeddedTitle(slug);
        if (known) open(known);
        else {
          runSearch(words, { model: { key: media }, audio: { key: 'all' } }, { fromUrl: true });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [route.name, route.item, route.slug, route.media, route.tmdbId, applyRoute, runSearch, writeUrl]);

  // /series/slug/watch sin item: resolver título y abrir reproductor
  useEffect(() => {
    if (route.name !== 'watch' || route.item) return undefined;
    const slug = route.slug;
    const media = route.media === 'tv' ? 'tv' : 'movie';
    if (!slug) {
      applyRoute({ name: 'home' }, { replace: true });
      return undefined;
    }
    const words = slug.replace(/[-_.]+/g, ' ').trim();
    let cancelled = false;
    api('/api/search', { q: words, type: media, audio: 'all', page: 1, mode: 'title' })
      .then(data => {
        if (cancelled) return;
        const results = data?.results ?? [];
        const match =
          (route.tmdbId && results.find(entry => entry.id === route.tmdbId && mediaOf(entry) === media)) ||
          results.find(entry => slugify(entry.title) === slug && mediaOf(entry) === media) ||
          results.find(entry => slugify(entry.title) === slug) ||
          results[0];
        if (!match) {
          applyRoute({ name: 'notfound', path: `${window.location.pathname}${window.location.search}` }, { replace: true });
          return;
        }
        applyRoute(
          {
            name: 'watch',
            item: match,
            season: route.season ?? null,
            episode: route.episode ?? null,
            room: route.room || activeRoom
          },
          { replace: true }
        );
      })
      .catch(() => {
        if (!cancelled) applyRoute({ name: 'home' }, { replace: true });
      });
    return () => {
      cancelled = true;
    };
  }, [route.name, route.item, route.slug, route.media, route.tmdbId, applyRoute, activeRoom]);

  // /buscar?q=… también sobrevive a un refresco.
  useEffect(() => {
    if (route.name !== 'search' || !route.loading || !route.query) return;
    if (activeSearchRef.current === route) return;
    runSearch(route.query, { filters: route.filters, smart: route.smart }, { fromUrl: true });
  }, [route, runSearch]);

  // «Mi lista» es de las cuentas: sin sesión no se muestra ni se cambia (lo que
  // ya estaba guardado en este dispositivo vuelve a aparecer al entrar).
  const myList = user ? saved : EMPTY_LIST;
  const isSaved = useCallback(
    item => Boolean(item) && myList.some(entry => mediaKey(entry) === mediaKey(item)),
    [myList]
  );

  const signedIn = Boolean(user);
  const toggleSaved = useCallback(item => {
    if (!item?.id) return;
    if (!signedIn) {
      requestLogin('list', () => setSaved(list =>
        list.some(entry => mediaKey(entry) === mediaKey(item)) ? list : [item, ...list]));
      return;
    }
    setSaved(list => {
      const key = mediaKey(item);
      if (list.some(entry => mediaKey(entry) === key)) {
        return list.filter(entry => mediaKey(entry) !== key);
      }
      return [item, ...list];
    });
  }, [signedIn]);

  const retryDetail = () => {
    if (!activeItem) return;
    detailCache.current.delete(cacheKey(activeItem));
    relatedCache.current.delete(cacheKey(activeItem));
    setDetailNonce(value => value + 1);
  };

  const catalogue = useMemo(
    () => (home ? [...(home.hero ?? []), ...(home.rows ?? []).flatMap(row => row.items ?? [])] : []),
    [home]
  );

  const homeSuggestions = useMemo(() => {
    const seen = new Set();
    return catalogue
      .filter(item => {
        if (!item?.id || !item?.title) return false;
        const key = mediaKey(item);
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      .slice(0, 6);
  }, [catalogue]);

  const suggestions = useSteadySuggestions({
    visible: route.name === 'home',
    scope: JSON.stringify([user?.id ?? null, locale, dubLang, parentalOn]),
    general: homeSuggestions,
    personal: recommendationScope && personalSuggestions?.scope === recommendationScope ? personalSuggestions.items : null,
    wantsPersonal: Boolean(recommendationScope)
  });

  const shufflePool = catalogue;

  const shuffle = () => {
    if (!shufflePool.length) return;
    openTitle(shufflePool[Math.floor(Math.random() * shufflePool.length)]);
  };

  const artItem = route.name === 'title' || route.name === 'watch' ? route.item : null;
  const artMedia = artItem ? (artItem.media ?? (artItem.kind === 'anime' ? 'tv' : artItem.kind)) : null;
  // La sala arma el título con el id en texto («194») y la ficha lo devuelve
  // como número: comparar sin normalizar dejaba la ficha sin cargar y, con el
  // modo cristiano, la página de reproducción en un spinner eterno.
  const detailMatches = Boolean(
    detail && artItem && String(detail.id) === String(artItem.id) && detail.kind === artMedia
  );
  const notFoundArt = route.name === 'notfound' ? home?.hero?.[0]?.backdrop || null : null;
  const art = notFoundArt || artItem?.backdrop || (detailMatches ? detail?.backdrop : null) || artItem?.poster || null;
  const restricted = Boolean(settings.parental && artItem && isRestrictedTitle(detailMatches ? detail : null, artItem));
  const upcomingWatch = route.name === 'watch' && detailMatches && (
    isUpcoming(detail?.public_release_date) ||
    isUpcoming(detail?.seasons?.find(season => season.number === Number(route.season))?.air_date)
  );

  const { active: tvMode, lite } = useTvMode();
  useTvNavigation({
    active: tvMode,
    currentRoute: [route.name, route.query ?? route.media ?? route.slug, artItem && mediaKey(artItem)].join('|'),
    ready: !route.loading && !upcomingWatch && (!(route.name === 'title' || route.name === 'watch') || detailMatches || Boolean(detailError)),
    onBack: route.name === 'home' ? null : back
  });

  useEffect(() => {
    if (upcomingWatch) applyRoute({ name: 'title', item: route.item }, { replace: true });
  }, [upcomingWatch, route.item, applyRoute]);

  // Título de pestaña, canonical y JSON-LD por pantalla (el backend hace lo
  // mismo en el HTML inicial para los buscadores y los previews de enlaces).
  useRouteSeo({
    route: route.name === 'tv' ? null : downloadOpen && route.name === 'home' ? { name: 'downloads' } : route,
    item: artItem,
    detail: detailMatches ? detail : null,
    t,
    locale
  });

  // Desde la ficha, el usuario casi siempre pulsa «Ver»: precarga el chunk del reproductor.
  useEffect(() => {
    if (route.name !== 'title') return undefined;
    const id = setTimeout(() => loadWatchView().catch(() => {}), 600);
    return () => clearTimeout(id);
  }, [route.name]);

  const routeFallback = (
    <main className="route-loading view" aria-busy="true" aria-label={t('common.loading')}>
      <div className="shell">
        <span className="route-loading__ring" />
      </div>
    </main>
  );

  return (
    <div className="app" data-view={route.name}>
      <AppBackdrop art={lite ? tmdbSize(art, 'w780') : art} />
      <ProfileHost onOpenTitle={openTitle} />
      <FriendsHost />
      <SiteGate />
      <TvRemoteHost onHome={openHome} onSearch={runSearch} />
      <AchievementUnlock />

      {/* En /watch el banner móvil va dentro de la columna lateral, no encima
          de la barra inferior: así no se juntan dos bloques sobre el vídeo. */}
      {route.name !== 'home' ? (
        <TopBar
          onHome={openHome}
          onBack={back}
          onSearch={runSearch}
          smart={smart}
          onSmartChange={changeSmart}
          onStop={stopSearch}
          busy={busy}
          onList={openList}
          onHistory={openHistory}
          onOpenNotification={openTitle}
          savedCount={myList.length}
          dubLang={dubLang}
          showMobileAd={route.name !== 'watch'}
          measureHeight={route.name === 'watch' || route.name === 'tv'}
          onDubLangChange={code => {
            setDubLang(code);
            try {
              localStorage.setItem('kinora_dub_lang', code);
            } catch {}
            setLocale(code);
            if (user) {
              saveSettings({ audio_lang: streamLangFor(code), ui_locale: resolveLocale(code) }).catch(() => {});
            }
          }}
        />
      ) : null}

      {route.name === 'home' ? (
        <SearchStage
          key="stage"
          suggestions={suggestions ?? []}
          suggestionsLoading={!suggestions && (homeLoading || homeSuggestions.length > 0)}
          busy={busy}
          canShuffle={shufflePool.length > 0}
          onSubmit={runSearch}
          smart={smart}
          onSmartChange={changeSmart}
          onStop={stopSearch}
          onOpen={openTitle}
          onList={openList}
          onSagas={openSagas}
          onHistory={openHistory}
          hasContinue={Boolean(tvMode && user?.id && listContinueWatching(user.id).length)}
          onBrowse={openBrowse}
          onTv={openTv}
          onShuffle={shuffle}
          dubLang={dubLang}
          onDubLangChange={code => {
            setDubLang(code);
            try {
              localStorage.setItem('kinora_dub_lang', code);
            } catch {}
            setLocale(code);
            if (user) {
              saveSettings({ audio_lang: streamLangFor(code), ui_locale: resolveLocale(code) }).catch(() => {});
            }
          }}
        />
      ) : null}

      {route.name === 'sagas' ? (
        <Suspense fallback={<main className="shell view"><p role="status">{t('sagas.loading')}</p></main>}>
          <SagaView
            route={route}
            parental={settings.parental}
            onSaga={openSagas}
            onRouteChange={changeSagaRoute}
            onTitle={openTitle}
            onPlay={openWatch}
          />
        </Suspense>
      ) : null}

      {route.name === 'search' ? (
        <BrowseView
          key={`search-${route.smart ? 'ia-' : ''}${route.query}`}
          eyebrow={t(route.smart ? 'search.smart' : 'search.eyebrow')}
          title={route.smart ? `“${route.query}”` : t('search.resultsFor', { q: route.query })}
          description={
            route.smart
              ? route.loading
                ? t('search.smartThinking')
                : route.ai?.ok ? route.ai.message : route.ai ? t('search.smartOffline') : ''
              : t('search.description', {
                  type: t(`types.${route.filters.type || 'all'}`),
                  audio: t(`audio.${route.filters.audio || 'all'}`)
                })
          }
          assistant={
            route.smart
              ? {
                  refine: route.ai?.refine,
                  onRefine: label =>
                    runSearch(`${route.query}, ${label.toLowerCase()}`, { filters: route.filters, smart: true })
                }
              : null
          }
          count={route.smart && route.loading ? undefined : route.items.length}
          items={route.items}
          loading={route.loading}
          error={route.error}
          onOpen={openTitle}
          onLoadMore={loadMoreSearch}
          hasMore={!route.loading && Boolean(route.cursor)}
          loadingMore={route.more}
          searchType={route.filters.type}
          filters={route.filters}
          onFiltersChange={route.smart ? null : filters => runSearch(route.query, { filters }, { refine: true })}
          emptyTitle={t(route.parentalFiltered ? 'parental.title' : 'search.emptyTitle')}
          emptyText={route.parentalFiltered ? t('parental.text') : route.smart ? t('search.smartEmpty') : t('search.emptyText', { q: route.query })}
          suggestions={['Dune', 'Breaking Bad', 'Your Name']}
          onSuggestion={text =>
            runSearch(text, { model: { key: route.filters.type }, audio: { key: route.filters.audio } })
          }
        />
      ) : null}

      {route.name === 'collection' ? (
        <Suspense fallback={routeFallback}>
          <MoviesView
            key={route.media}
            media={route.media}
            count={route.items.length}
            items={route.items}
            loading={route.loading}
            error={route.error}
            onLoadMore={loadMoreCollection}
            hasMore={Boolean(route.cursor)}
            loadingMore={route.more}
            filters={route.filters ?? EMPTY_COLLECTION_FILTERS}
            onFiltersChange={changeCollectionFilters}
            onOpen={openTitle}
            onPlay={openWatch}
            onResume={openEntry}
            onList={openList}
            onSagas={openSagas}
            onLogin={() => requestLogin()}
            isSaved={isSaved}
            onToggleSaved={toggleSaved}
            saved={myList}
            continueItems={user?.id ? listContinueWatching(user.id) : EMPTY_LIST}
            signedIn={signedIn}
            parental={parentalOn}
          />
        </Suspense>
      ) : null}

      {route.name === 'history' ? (
        <Suspense fallback={routeFallback}>
        <HistoryView
          key={`history-${historyTick}`}
          continueItems={user?.id ? listContinueWatching(user.id) : []}
          historyItems={user?.id ? listHistory(user.id) : []}
          onOpen={openEntry}
          onClear={() => {
            if (user?.id) {
              clearHistory(user.id);
              clearWatched(user.id);
            }
            setHistoryTick(n => n + 1);
          }}
        />
        </Suspense>
      ) : null}

      {route.name === 'list' ? (
        <BrowseView
          key="mi-lista"
          eyebrow={t('nav.list')}
          title={t('nav.list')}
          description=""
          count={myList.length}
          items={myList}
          onOpen={openTitle}
          emptyTitle={t(user ? 'browse.emptyTitle' : 'auth.title')}
          emptyText={t(user ? 'browse.emptyText' : 'auth.subtitle')}
          promo={<AdPanel snug className="browse__top-ad" creative={wide ? AD_CREATIVES.leaderboard : AD_CREATIVES.mobile} label={t('ads.label')} />}
          endPromo={<ResponsiveBanner className="browse__end-ad" />}
          action={
            <button type="button" className="btn btn--info browse__head-action"
              onClick={user ? openHome : () => requestLogin('list')}>
              {t(user ? 'footer.explore' : 'auth.login')}
            </button>
          }
        />
      ) : null}

      {route.name === 'notfound' ? (
        <NotFoundView
          home={home}
          onOpen={openTitle}
          onHome={openHome}
          onBrowse={openBrowse}
          onSagas={openSagas}
          onTv={openTv}
        />
      ) : null}

      {route.name === 'events' ? (
        <Suspense fallback={routeFallback}>
          <EventsView onOpenEvent={id => go({ name: 'event', eventId: id })} />
        </Suspense>
      ) : null}

      {route.name === 'event' ? (
        <Suspense fallback={routeFallback}>
          <EventRoom key={`event-${route.eventId}`} eventId={route.eventId} onBack={back} />
        </Suspense>
      ) : null}

      {route.name === 'tv' ? (
        <Suspense fallback={routeFallback}>
          <TvView slug={route.slug || ''} onSelectChannel={selectTvChannel} />
        </Suspense>
      ) : null}

      {route.name === 'title' && !route.item ? (
        <main className="route-loading view" aria-busy="true" aria-label={t('common.loading')}>
          <div className="shell">
            <span className="route-loading__ring" />
          </div>
        </main>
      ) : null}

      {route.name === 'title' && route.item ? (
        <TitleView
          onRoom={openRoomModal}
          key={`title-${mediaKey(route.item)}`}
          item={route.item}
          detail={detailMatches ? detail : null}
          loading={detailLoading}
          error={detailError}
          related={related}
          relatedLoading={relatedLoading}
          shelves={titleShelves}
          shelvesLoading={shelvesLoading}
          saved={isSaved(route.item)}
          restricted={restricted}
          audioLang={streamLangFor(dubLang)}
          continueItems={user?.id ? listContinueWatching(user.id).filter(entry => !parentalOn || !isRestrictedTitle(null, entry)) : EMPTY_LIST}
          onToggleSaved={toggleSaved}
          onPlay={openWatch}
          onResume={openEntry}
          onOpen={openTitle}
          onRetry={retryDetail}
        />
      ) : null}

      {route.name === 'watch' && (upcomingWatch || (!detailMatches && !detailError)) ? (
        // Comprobar el estreno y la clasificación antes de buscar una fuente.
        <main className="route-loading view" aria-busy="true" aria-label={t('common.loading')}>
          <div className="shell">
            <span className="route-loading__ring" />
          </div>
        </main>
      ) : route.name === 'watch' && restricted ? (
        <RestrictedView onBack={back} />
      ) : route.name === 'watch' ? (
        <Suspense fallback={routeFallback}>
        <WatchView
          onRoom={openRoomModal}
          key={`watch-${mediaKey(route.item)}`}
          item={route.item}
          detail={detailMatches ? detail : null}
          loading={detailLoading}
          error={detailError}
          related={related}
          relatedLoading={relatedLoading}
          initialSeason={route.season}
          initialEpisode={route.episode}
          saved={isSaved(route.item)}
          onToggleSaved={toggleSaved}
          onOpenTitle={openTitle}
          onSwapTitle={swapWatch}
          parental={parentalOn}
          preferredLang={streamLangFor(dubLang)}
          room={route.room || activeRoom}
          initialProgress={
            user?.id && route.item
              ? getProgress(user.id, {
                  id: route.item.id,
                  media:
                    route.item.media === 'tv' || route.item.kind === 'tv' || route.item.kind === 'anime'
                      ? 'tv'
                      : 'movie',
                  season: route.season || 1,
                  episode: route.episode || 1
                })
              : null
          }
          userId={user?.id || null}
          onProgress={
            user?.id
              ? (currentTime, duration, meta = {}) => {
                  if (!meta?.id) return;
                  saveProgress(user.id, {
                    ...meta,
                    currentTime,
                    duration
                  });
                  const watchedKey = `${user.id}:${mediaKey(meta)}`;
                  if (lastWatchedTitle.current !== watchedKey) {
                    lastWatchedTitle.current = watchedKey;
                    syncWatched(user.id, meta, { refresh: true });
                    setHistoryTick(n => n + 1);
                  }
                }
              : null
          }
        />
        </Suspense>
      ) : null}
      <CookieBanner />
      {route.name === 'tv' ? null : (
        <Footer onHome={openHome} onList={openList} onBrowse={openBrowse} onTv={openTv} />
      )}
      {downloadOpen ? (
        <Suspense fallback={null}>
          <DownloadPanel open onClose={closeDownloads} />
        </Suspense>
      ) : null}
      {feedbackOpen && user ? (
        <Suspense fallback={null}>
          <FeedbackPanel key={user.id} userId={user.id} audioLanguage={dubLang} onClose={() => setFeedbackOpen(false)}
            onLogin={() => { setFeedbackOpen(false); window.dispatchEvent(new Event('kinora:login')); }} />
        </Suspense>
      ) : null}
      <OverlayScrollbar />
      <RoomModal
        open={roomModal.open}
        onClose={closeRoomModal}
        item={roomModal.item}
        season={roomModal.season}
        episode={roomModal.episode}
      />
    </div>
  );
}
