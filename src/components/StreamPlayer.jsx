/**
 * Player HLS/MP4 con hls.js + controles glass propios.
 * (Video.js VHS marcaba VOD como LIVE y no pedía segmentos.)
 */
'use client';

import { useEffect, useId, useRef, useState, useCallback } from 'react';
import { mediaCommand } from '../lib/tvKeys';
import { reportDirectRoute } from '../lib/media';
import {
  Captions,
  Cast,
  Check,
  ChevronLeft,
  ChevronRight,
  Cloud,
  Lock,
  LockOpen,
  Maximize,
  Minimize,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  Languages,
  Settings,
  RefreshCw,
  Monitor,
  Volume2,
  VolumeX
} from 'lucide-react';
import './StreamPlayer.css';
import { randomVerse } from '../lib/verses';
import Psalm91 from './Psalm91';
import CastPanel from './CastPanel';
import { castControls, castSupported, connectCast, loadOnCast, useCast } from '../lib/cast';
import { getCachedSub, setCachedSub } from '../lib/subCache';
import {
  levelsOver, preferredOption, qualityOptions, savedQuality, saveQuality, sourceOptions, standardHeight, withQuality
} from '../lib/qualityLevels';
import { capController, fitDevice, smoothHeight, smoothTop } from '../lib/deviceQuality';
import { canShowPersonalizedAds } from '../lib/cookies.js';
import { PREROLL_VAST, fireAdPixel, loadVastPreroll } from '../lib/ads';
import { useT } from '../i18n';
import { AUDIO_LANGS as DEFAULT_AUDIO_LANGS, labelForLang } from '../lib/audioLangs';
import { pickSubtitle, pickTrack } from '../lib/tracks';
import { useTvMode } from '../lib/tvMode';
import { prepareHlsPlayback } from '../lib/hlsStartup';
import { continuityLoader } from '../lib/fmp4Continuity';
import { renewedUrl, swapHlsLink } from '../lib/linkRenewal';
import {
  bufferedAhead, bufferedTrack, holeJumpTarget, liveResumeTarget, needsVodBufferReserve, VOD_BUFFER_IDLE, VOD_BUFFER_NORMAL, VOD_BUFFER_RESERVE,
} from '../lib/playbackBuffer';

// Etiqueta corta junto a «idioma» cuando el enlace no trae el doblaje de siempre.
const AUDIO_TAGS = { vf: 'VF', vostfr: 'VOSTFR', vo: 'VO' };
const SOURCE_TIMEOUT = 18_000;
const HLS_VOD_STARTUP_TIMEOUT = 75_000;
const HLS_VOD_RETRY = { maxNumRetry: 1, retryDelayMs: 500, maxRetryDelayMs: 1_000 };
const STALL_WINDOW = 60_000;
const STALL_MIN_DURATION = 2_000;
const REPEATED_STALL_TIMEOUT = 5_000;
// Segmentos que el origen ya no tiene (404/410): se saltan en vez de esperar.
// Muchos seguidos significan una copia rota y se cambia de fuente.
const MISSING_SEGMENT_WINDOW = 180_000;
const MISSING_SEGMENT_LIMIT = 4;
// Atasco al final de un tramo con video descargado más adelante.
const HOLE_STALL_MS = 1_500;
// Corte de red a mitad de la película (wifi, DNS caído): se espera a que vuelva
// reintentando cada pocos segundos en vez de descartar la fuente al instante.
const NETWORK_WAIT_MS = 60_000;
const NETWORK_RETRY_MS = 3_000;
// Pasado este tiempo, un fallo de red suele ser el enlace caducado (una pausa larga).
const LINK_OLD_MS = 180_000;
const LIVE_BUSY_TRIES = 10;
// Un canal que se cortó en automático no vuelve a probar más calidad hasta pasado este tiempo.
const LIVE_CALM_MS = 180_000;
const MAX_VOLUME = 2;
// Pre-carga hls.js inmediatamente al importar el módulo (sin esperar al click de play)
let hlsPromise = null;
if (typeof window !== 'undefined') {
  // Lanzar la carga en background para que esté lista cuando el usuario pulse Play
  setTimeout(() => loadHls().catch(() => {}), 0);
}
// Altura que este equipo mueve sin tirones; 0 mientras no se sepa o si puede con todas.
let deviceHeight = 0;
smoothHeight().then(height => { deviceHeight = height; });
const forDevice = entry => fitDevice(entry, deviceHeight);

function loadHls() {
  if (hlsPromise) return hlsPromise;
  // hls.js va en el bundle propio (chunk aparte): sin CDN externo ni script sin SRI.
  hlsPromise = import('hls.js').then(mod => {
    const Hls = mod.default || mod;
    if (!Hls) throw new Error('Hls load fail');
    return Hls;
  }).catch(error => {
    hlsPromise = null;
    throw error;
  });
  return hlsPromise;
}

let mpegtsPromise = null;

/** MPEG-TS progresivo (archivo, no playlist): lo demuxa mpegts.js. */
function loadMpegts() {
  if (mpegtsPromise) return mpegtsPromise;
  mpegtsPromise = import('mpegts.js')
    .then(mod => mod.default || mod)
    .catch(error => {
      mpegtsPromise = null;
      throw error;
    });
  return mpegtsPromise;
}

function isMpegTs(url, type) {
  const t = (type || '').toLowerCase();
  if (t === 'ts' || t === 'mpegts' || t === 'video/mp2t') return true;
  const low = (url || '').toLowerCase().split('?')[0];
  return low.endsWith('.ts');
}

function isHls(url, type) {
  const t = (type || '').toLowerCase();
  if (t === 'mp4' || t === 'video/mp4') return false;
  const low = (url || '').toLowerCase().split('?')[0];
  if (low.includes('.mp4')) return false;
  if (low.includes('.m3u8')) return true;
  // proxy_url relativo sin extensión: confiar en type (default hls)
  return t === 'hls' || t === '' || t === 'application/x-mpegurl';
}

function streamsKey(streams) {
  if (!streams?.length) return '';
  return streams.map(s => `${s.proxy_url || ''}|${s.url || ''}`).join(';;');
}

function fmt(s) {
  if (!Number.isFinite(s) || s < 0) s = 0;
  const total = Math.floor(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
  return `${m}:${String(sec).padStart(2, '0')}`;
}

const isTyping = target => {
  if (!target) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
};

function isLocalMedia(src) {
  try {
    return Boolean(src) && new URL(src, window.location.href).origin === window.location.origin;
  } catch {
    return false;
  }
}

export default function StreamPlayer({
  streams = [],
  poster = '',
  /** Canal en vivo: sin línea de tiempo ni saltos, con distintivo EN VIVO */
  live = false,
  autoPlay = false,
  emptyText = '',
  loading = false,
  loadingText = '',
  tmdbId = null,
  imdbId = null,
  mediaType = 'movie',
  season = null,
  episode = null,
  audioLang = 'es-MX',
  availableLangs = null,
  onAudioLangChange = null,
  /** Audio original: idioma de los subtítulos que lo acompañan (vacío si está doblado). */
  subsLang = '',
  /** Esos subtítulos no vienen en el vídeo: se buscan y se activan aquí. */
  externalSubs = false,
  /** Aviso breve al empezar (p. ej. que no hay doblaje). */
  notice = '',
  onRequestStreams = null,
  // Arranca sin la portada de «Reproducir» (TV en vivo tras el primer canal).
  startImmediately = false,
  /** Callback opcional: () => Promise|void — re-pide /api/stream sin recargar la página */
  onReResolve = null,
  onOutcome = null,
  /**
   * "Cambiar de proveedor": busca otro servidor para el mismo título e idioma.
   * Debe resolver a true si hay stream nuevo y a false si no quedan proveedores
   * (en ese caso el vídeo actual sigue reproduciéndose sin tocar nada).
   */
  onSwitchProvider = null,
  /** Se abre el panel de proveedores: buen momento para ir buscando el siguiente. */
  onPrepareSwitch = null,
  /** () => Promise<streams|null>: enlaces nuevos del mismo proveedor, sin reiniciar el video. */
  onRenewLink = null,
  /** Proveedores ya cargados: [{ id, label }] para el panel desplegable. */
  providers = [],
  /** id del proveedor que se está viendo ahora mismo */
  activeProvider = null,
  /** id → vuelve a ese proveedor sin perder la posición */
  onSelectProvider = null,
  /** Segundos guardados (historial) para retomar */
  initialTime = 0,
  /** (currentTime, duration) — solo con sesión */
  onProgress = null,
  /** Nombre que se ve en la TV al transmitir. */
  title = '',
  /** Identifica un canal al transmitir (las películas usan su id de TMDB). */
  castId = ''
}) {
  const t = useT();
  const { active: tvMode, lite } = useTvMode();
  const liteRef = useRef(lite);
  liteRef.current = lite;
  const panelId = useId();


  const videoRef = useRef(null);
  const reResolve = useRef(onReResolve);
  const trackLangs = useRef({});
  trackLangs.current = { audio: live || subsLang ? '' : audioLang, subs: externalSubs ? '' : subsLang };
  useEffect(() => { reResolve.current = onReResolve; }, [onReResolve]);
  const renewLink = useRef(onRenewLink);
  useEffect(() => { renewLink.current = onRenewLink; }, [onRenewLink]);
  const prepareSwitch = useRef(onPrepareSwitch);
  useEffect(() => { prepareSwitch.current = onPrepareSwitch; }, [onPrepareSwitch]);
  // Aviso de si la señal cargó (true) o se agotaron las fuentes (false).
  const outcome = useRef(onOutcome);
  useEffect(() => { outcome.current = onOutcome; }, [onOutcome]);
  const [mediaRevision, setMediaRevision] = useState(0);
  const pendingNativeRef = useRef(null);
  const audioGraphRef = useRef(null);
  const volumeRef = useRef(1);
  const onProgressRef = useRef(onProgress);
  const initialTimeRef = useRef(Number(initialTime) || 0);
  const lastSavedRef = useRef(0);
  const appliedInitialRef = useRef(false);

  const rootRef = useRef(null);
  const hlsRef = useRef(null);
  const mpegtsRef = useRef(null);
  const startupRef = useRef(null);
  const barRef = useRef(null);
  const attemptRef = useRef({ index: 0, fallback: false });
  const dragRef = useRef(false);
  const subUrlRef = useRef(null);
  const key = streamsKey(streams);

  const [failedSource, setFailedSource] = useState(null);
  const exhausted = Boolean(streams?.length) && failedSource === key;
  useEffect(() => { if (exhausted) outcome.current?.(false); }, [exhausted]);
  const [playing, setPlaying] = useState(false);
  const [ready, setReady] = useState(false);
  const [current, setCurrent] = useState(0);
  const [duration, setDuration] = useState(0);
  const [bufferTrack, setBufferTrack] = useState('none');
  const syncBufferTrack = useCallback((video, position = video.currentTime) => {
    if (live || dragRef.current) return;
    setBufferTrack(bufferedTrack(video.buffered, video.duration, position));
  }, [live]);
  const [muted, setMuted] = useState(false);
  const [volume, setVolume] = useState(1);
  const [panel, setPanel] = useState(null);
  const [locked, setLocked] = useState(false);
  const settingsRef = useRef(null);
  const cloudRef = useRef(null);
  const mobileVolumeRef = useRef(null);
  const panelRef = useRef(null);
  const lastPanelRef = useRef('');
  const lockRef = useRef(null);
  const unlockRef = useRef(null);
  const [full, setFull] = useState(false);
  const [ui, setUi] = useState(true);
  const hideTimer = useRef(0);
  const playingRef = useRef(false);

  // Subtítulos (OpenSubtitles vía backend)
  const [subLoading, setSubLoading] = useState(false);
  const [subList, setSubList] = useState([]);
  const [subError, setSubError] = useState('');
  const [activeSub, setActiveSub] = useState(null); // { file_id, label, language }
  const canSubs = Boolean(tmdbId || imdbId);
  const [userStarted, setUserStarted] = useState(false);
  const [buffering, setBuffering] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const pauseAtRef = useRef(0);
  const resumePosRef = useRef(0);
  const seekTargetRef = useRef(null);
  const seekTo = useCallback(position => {
    const video = videoRef.current;
    if (!video || !Number.isFinite(position)) return;
    seekTargetRef.current = position;
    resumePosRef.current = position;
    appliedInitialRef.current = true;
    video.currentTime = position;
    setCurrent(position);
    syncBufferTrack(video, position);
  }, [syncBufferTrack]);
  const recoverTriesRef = useRef(0);
  const hadPlaybackRef = useRef(false); // llegó a reproducir de verdad
  const reResolveTriesRef = useRef(0);
  const reResolvingRef = useRef(false);
  const userStartedRef = useRef(false);
  const beginRef = useRef(() => {});
  // Transmitir a Chromecast. `castingRef` = lo que la TV reproduce, si es este título.
  const cast = useCast(userStarted && !tvMode);
  const castTag = castId || [mediaType, tmdbId || imdbId || '', season ?? '', episode ?? ''].join(':');
  const casting = cast.media?.tag === castTag ? cast.media : null;
  const castingRef = useRef(casting);
  castingRef.current = casting;
  const castWantedRef = useRef(false);
  const castPositionRef = useRef(null);
  const [castSending, setCastSending] = useState(false);
  const [castRequest, setCastRequest] = useState(0);
  const [verse] = useState(() => randomVerse());
  // null | 'ad' — anuncio antes de reproducir (Google AdSense slot)
  const [adPhase, setAdPhase] = useState(null);
  // Aviso rojo discreto sobre el proveedor ("no hay más", fallo de red…)
  const [providerNote, setProviderNote] = useState('');
  const [switchingProvider, setSwitchingProvider] = useState(false);
  const providerNoteTimer = useRef(0);
  const [adLeft, setAdLeft] = useState(7);
  const adTimerRef = useRef(0);
  // Creatividad del preroll (VAST). null = cargando / sin relleno.
  const [preroll, setPreroll] = useState(null);
  const [adStatus, setAdStatus] = useState('idle');
  const adVideoRef = useRef(null);

  // Etiqueta de audio del enlace en reproducción (FR: vf / vostfr).
  const [audioTag, setAudioTag] = useState('');

  // Calidad adaptativa (niveles de hls.js)
  const [levels, setLevels] = useState([]);
  const [quality, setQuality] = useState(-1);
  // Calidades en enlaces aparte: cambiar de una a otra vuelve a cargar en el mismo minuto.
  const [variants, setVariants] = useState({ options: [], height: 0 });
  const pickedHeightRef = useRef(0);
  // Mejor calidad automática para este equipo; null si puede con todas.
  const deviceTopRef = useRef(null);
  const reloadSourceRef = useRef(null);
  const [videoHeight, setVideoHeight] = useState(0);

  // Doble toque para saltar ±10 s
  const tapRef = useRef({ time: 0, x: 0 });
  const singleTapRef = useRef(0);
  const flashTimerRef = useRef(0);
  const [flash, setFlash] = useState(null);
  const hoveringRef = useRef(false);
  const mouseRef = useRef({ x: -1, y: -1, active: false });
  // Ref de buffering para usarlo dentro de closures sin capturar state stale.
  const bufferingRef = useRef(false);
  // Estado de los controles en el instante del toque: decide si el toque
  // reproduce/pausa o solo los muestra (móvil).
  const uiRef = useRef(ui);
  const surfaceVisibleRef = useRef(true);

  playingRef.current = playing;
  uiRef.current = ui;

  useEffect(() => {
    onProgressRef.current = onProgress;
  }, [onProgress]);

  useEffect(() => {
    initialTimeRef.current = Number(initialTime) || 0;
  }, [initialTime]);

  // Historial: retomar posición + guardar progreso (throttle ~5 s)
  useEffect(() => {
    const video = videoRef.current;
    // Sin fuentes no hay nada que guardar: al cambiar de episodio, el video que se va
    // todavía avisa y su minuto acababa en el episodio nuevo.
    if (!video || !key) return undefined;

    const report = (force = false) => {
      // El video se prepara antes de pulsar «Reproducir»: eso no es haberlo visto.
      if (!userStartedRef.current && !hadPlaybackRef.current) return;
      if (seekTargetRef.current !== null || video.seeking) return;
      const cur = video.currentTime || 0;
      const dur = video.duration || 0;
      if (!Number.isFinite(cur) || cur < 5) return;
      if (!force && Math.abs(cur - lastSavedRef.current) < 5) return;
      lastSavedRef.current = cur;
      try {
        onProgressRef.current?.(cur, Number.isFinite(dur) ? dur : 0);
      } catch {
        /* ignore */
      }
    };

    const onTime = () => {
      report(false);
    };

    const applyInitial = () => {
      if (appliedInitialRef.current) return;
      const want = initialTimeRef.current;
      const dur = video.duration || 0;
      if (!Number.isFinite(dur) || dur <= 0) return;
      if (want >= 15 && Number.isFinite(dur) && dur > 60 && want < dur * 0.92) {
        try {
          video.currentTime = want;
          setCurrent(want);
          resumePosRef.current = want;
          syncBufferTrack(video, want);
        } catch {
          /* ignore */
        }
      }
      appliedInitialRef.current = true;
    };

    const onMeta = () => applyInitial();
    const onPause = () => report(true);
    const onEnded = () => report(true);
    // En el celular la página se cierra sin más aviso que este.
    const onHide = () => { if (document.visibilityState === 'hidden') report(true); };

    video.addEventListener('timeupdate', onTime);
    video.addEventListener('loadedmetadata', onMeta);
    video.addEventListener('durationchange', onMeta);
    video.addEventListener('pause', onPause);
    video.addEventListener('ended', onEnded);
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('pagehide', onPause);

    return () => {
      report(true);
      video.removeEventListener('timeupdate', onTime);
      video.removeEventListener('loadedmetadata', onMeta);
      video.removeEventListener('durationchange', onMeta);
      video.removeEventListener('pause', onPause);
      video.removeEventListener('ended', onEnded);
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('pagehide', onPause);
    };
  }, [streams, key, mediaRevision, syncBufferTrack]);


  const destroyHls = () => {
    if (hlsRef.current) {
      try {
        hlsRef.current.destroy();
      } catch {
        /* ignore */
      }
      hlsRef.current = null;
    }
  };

  const destroyMpegts = () => {
    if (mpegtsRef.current) {
      try {
        mpegtsRef.current.destroy();
      } catch {
        /* ignore */
      }
      mpegtsRef.current = null;
    }
  };

  const pickSrc = useCallback(list => {
    const { index, fallback } = attemptRef.current;
    if (index >= list.length) return null;
    const entry = withQuality(list[index], pickedHeightRef.current);
    // Worker resolve: el player pide JSON y luego usa la URL limpia
    if (entry.resolve_url && !entry.url && !entry.proxy_url) {
      return { src: entry.resolve_url, type: 'resolve', entry };
    }
    const directUrl = entry.direct === false ? null : entry.url;
    const preferDirect = entry.direct === true && directUrl;
    const primaryUrl = preferDirect ? directUrl : (entry.proxy_url || directUrl);
    const fallbackUrl = preferDirect ? entry.proxy_url : (entry.proxy_url && directUrl);
    const src = fallback ? fallbackUrl : primaryUrl;
    if (!src) return null;
    return { src, type: entry.type, entry };
  }, []);

  const advance = useCallback(list => {
    const { index, fallback } = attemptRef.current;
    const entry = withQuality(list[index], pickedHeightRef.current);
    if (!fallback && entry?.proxy_url && entry.direct !== false && entry.url && entry.url !== entry.proxy_url) {
      attemptRef.current = { index, fallback: true };
    } else if (entry?.picked) {
      // La calidad pedida no cargó: se vuelve a la que trae la fuente antes de dejarla.
      pickedHeightRef.current = 0;
      attemptRef.current = { index, fallback: false };
    } else {
      attemptRef.current = { index: index + 1, fallback: false };
    }
  }, []);

  useEffect(() => {
    reResolveTriesRef.current = 0;
    hadPlaybackRef.current = false;
    resumePosRef.current = 0;
    seekTargetRef.current = null;
    appliedInitialRef.current = false;
  }, [tmdbId, mediaType, season, episode, audioLang]);

  useEffect(() => {
    const pendingNative = !loading && pendingNativeRef.current?.key === key ? pendingNativeRef.current : null;
    pendingNativeRef.current = null;
    if (!pendingNative) {
      attemptRef.current = { index: 0, fallback: false };
      pickedHeightRef.current = 0;
    }
    setFailedSource(null);
    setReady(false);
    setPlaying(false);
    setBuffering(false);
    recoverTriesRef.current = 0;
    setCurrent(0);
    setDuration(0);
    setBufferTrack('none');
    setLevels([]);
    setQuality(-1);
    setVariants({ options: [], height: 0 });
    setAudioTag('');
    destroyHls();

    const video = videoRef.current;
    if (video) {
      video.removeAttribute('src');
      video.load();
    }

    if (!streams?.length || loading || !video) return undefined;

    let cancelled = false;
    const list = pendingNative?.list || streams.map(forDevice);
    let disposeSource = () => {};
    // Cada aviso vale una vez, aunque se vuelva a la misma fuente al cambiar de calidad.
    const reported = new Set();

    const tryLoad = async (native, paused = false) => {
      if (cancelled) return;
      disposeSource();
      const chosen = native?.chosen || pickSrc(list);
      if (!chosen) {
        const midPlay =
          hadPlaybackRef.current &&
          (resumePosRef.current > 15 || video.currentTime > 15);
        if (typeof reResolve.current === 'function' && reResolveTriesRef.current < (midPlay ? 2 : 1) && !reResolvingRef.current) {
          reResolveTriesRef.current += 1;
          reResolvingRef.current = true;
          resumePosRef.current = seekTargetRef.current ?? (video.currentTime || resumePosRef.current);
          setBuffering(true);
          Promise.resolve()
            .then(() => reResolve.current?.({ position: resumePosRef.current, reason: midPlay ? 'mid_play_exhaust' : 'startup_exhaust' }))
            .then(ok => {
              if (!ok && !cancelled) {
                setBuffering(false);
                setFailedSource(key);
              }
            })
            .catch(() => {
              if (!cancelled) {
                setBuffering(false);
                setFailedSource(key);
              }
            })
            .finally(() => {
              reResolvingRef.current = false;
            });
          return;
        }
        setBuffering(false);
        setFailedSource(key);
        return;
      }

      // Al cambiar de calidad en pausa, sigue en pausa.
      const wantsPlay = () => !paused && (autoPlay || userStartedRef.current);
      setReady(false);
      if (wantsPlay()) setBuffering(true);
      setAudioTag(chosen.entry?.audio || '');
      setVariants({ options: sourceOptions(list[attemptRef.current.index]), height: chosen.entry?.height || 0 });

      let active = true;
      let deadline;
      let retryTimer;
      let startup;
      let playedSource = false;
      let startedSource = false;
      let updateVodBuffer;
      let holeTimer;
      let pendingSkip = null;
      let missingSegments = [];
      let stalledAt = null;
      let networkWaitStart = null;
      let recentStalls = [];
      let lastMediaTime = video.currentTime;
      const controller = new AbortController();
      const canContinue = () => active && !cancelled;
      const clearDeadline = () => {
        window.clearTimeout(deadline);
        deadline = undefined;
      };
      const report = played => {
        const ticket = chosen.entry?.feedback;
        if (!ticket || reported.has(ticket)) return;
        reported.add(ticket);
        reportDirectRoute(ticket, played);
      };
      const unloadSource = () => {
        resumePosRef.current = seekTargetRef.current ?? (video.currentTime || resumePosRef.current);
        disposeSource();
        destroyHls();
        destroyMpegts();
        setLevels([]);
        setQuality(-1);
        video.removeAttribute('src');
        video.load();
      };
      const failSource = () => {
        if (!canContinue()) return;
        report(false);
        unloadSource();
        advance(list);
        tryLoad();
      };
      reloadSourceRef.current = height => {
        if (!canContinue()) return;
        const stopped = video.paused;
        unloadSource();
        pickedHeightRef.current = height;
        attemptRef.current = { ...attemptRef.current, fallback: false };
        tryLoad(undefined, stopped);
      };
      const armDeadline = (delay = SOURCE_TIMEOUT) => {
        if (deadline === undefined) deadline = window.setTimeout(failSource, delay);
      };
      const onWaiting = () => {
        if (!autoPlay && !userStartedRef.current) return;
        updateVodBuffer?.(true);
        // Esperando a que vuelva la red: el plazo de la fuente no corre.
        if (networkWaitStart !== null) return;
        if (!live && playedSource && !video.seeking && !video.paused && stalledAt === null) {
          stalledAt = performance.now();
          recentStalls = recentStalls.filter(at => stalledAt - at <= STALL_WINDOW);
          if (recentStalls.length >= 2) {
            clearDeadline();
            armDeadline(REPEATED_STALL_TIMEOUT);
            return;
          }
        }
        armDeadline();
      };
      const onSourcePlaying = () => {
        report(true);
        clearDeadline();
        const now = performance.now();
        if (stalledAt !== null && now - stalledAt >= STALL_MIN_DURATION) recentStalls.push(now);
        stalledAt = null;
        playedSource = true;
        startedSource = true;
        updateVodBuffer?.(true);
      };
      const resetStalls = () => {
        playedSource = false;
        stalledAt = null;
        recentStalls = [];
      };
      const onSourceSeek = () => {
        // Hls.js mueve unas décimas el cabezal al rellenar un hueco.
        // Solo un salto real de posición invalida el historial de cortes.
        if (Math.abs(video.currentTime - lastMediaTime) <= 1) return;
        resetStalls();
        clearDeadline();
        if (!video.paused && (autoPlay || userStartedRef.current)) armDeadline(30_000);
      };
      const onIdleReady = () => {
        if (video.paused && !autoPlay && !userStartedRef.current) clearDeadline();
      };
      const onNativeError = () => {
        if (!hlsRef.current) failSource();
      };
      const onSourceMeta = () => {
        const position = seekTargetRef.current ?? resumePosRef.current;
        if (position >= 0 && Number.isFinite(video.duration) && position < video.duration && Math.abs(video.currentTime - position) > 0.25) {
          video.currentTime = position;
        }
        onIdleReady();
      };
      const listeners = {
        loadedmetadata: onSourceMeta,
        canplay: clearDeadline,
        playing: onSourcePlaying,
        waiting: onWaiting,
        play: onWaiting,
        timeupdate: () => {
          updateVodBuffer?.();
          if (video.seeking || video.readyState < 2) return;
          lastMediaTime = video.currentTime;
          // Un salto puede quedar más adelante de lo pedido (huecos del video): también terminó.
          // Exigir la posición exacta dejaba el minuto sin guardarse hasta salir.
          if (seekTargetRef.current !== null && lastMediaTime > seekTargetRef.current - 2) {
            seekTargetRef.current = null;
          }
          if (seekTargetRef.current === null) resumePosRef.current = lastMediaTime;
        },
        seeking: onSourceSeek,
        pause: () => {
          resetStalls();
          if (video.readyState >= 1) clearDeadline();
        },
        error: onNativeError
      };
      Object.entries(listeners).forEach(([event, listener]) => video.addEventListener(event, listener));
      disposeSource = () => {
        active = false;
        startup?.dispose();
        startupRef.current = null;
        clearDeadline();
        window.clearTimeout(retryTimer);
        window.clearInterval(holeTimer);
        controller.abort();
        Object.entries(listeners).forEach(([event, listener]) => video.removeEventListener(event, listener));
      };
      recoverTriesRef.current = 0;
      armDeadline();

      let playSrc = native?.src || chosen.src;
      let playType = chosen.type;

      // Worker solo resolvió: JSON con URL limpia → el browser baja el media
      if (!native && (playType === 'resolve' || chosen.entry?.resolve_url)) {
        try {
          const res = await fetch(chosen.entry.resolve_url || playSrc, { signal: controller.signal });
          const data = await res.json();
          if (!canContinue()) return;
          const first = data?.streams?.[0];
          if (!data?.ok || !first?.url) {
            console.warn('[resolve] fail', data);
            failSource();
            return;
          }
          playSrc = first.url;
          playType = first.type || 'hls';
          // Mantener host exacto del Worker; quitar r=e si parece modo referer
          try {
            const u = new URL(playSrc);
            if (u.searchParams.get('r') === 'e') {
              u.searchParams.delete('r');
              playSrc = u.toString();
            }
          } catch {
            /* keep original */
          }
          // Candidatos extra del worker como siguientes intentos
          if (Array.isArray(data.streams) && data.streams.length > 1) {
            for (let i = 1; i < data.streams.length; i++) {
              const s = data.streams[i];
              if (s?.url) list.push({ url: s.url, type: s.type || 'hls', direct: true, ref: s.ref || '' });
            }
          }
        } catch (err) {
          if (canContinue()) console.warn('[resolve] error', err);
          failSource();
          return;
        }
      }

      const useNativeSource = () => {
        if (audioGraphRef.current?.gain && !isLocalMedia(playSrc)) {
          // Web Audio would mute a cross-origin native source on the old element.
          pendingNativeRef.current = {
            key, list, chosen, src: playSrc, track: video.querySelector('track[data-kinora]')
          };
          volumeRef.current = Math.min(volumeRef.current, 1);
          setVolume(volumeRef.current);
          setMediaRevision(value => value + 1);
          return;
        }
        if (native?.track) {
          video.append(native.track);
          native.track.track.mode = 'showing';
        }
        video.src = playSrc;
        video.load();
        setReady(true);
        if (wantsPlay()) video.play().catch(() => {});
      };

      if (!native && isMpegTs(playSrc, playType)) {
        try {
          const Mpegts = await loadMpegts().catch(() => null);
          if (!canContinue()) return;
          if (!Mpegts?.isSupported?.()) {
            console.warn('[mpegts] MSE no disponible');
            failSource();
            return;
          }
          // Sin decodificador H.265 el vídeo entra en negro y con sonido: si se sabe que
          // la fuente es H.265, se pasa a la siguiente.
          if (Mpegts.getFeatureList?.().mseH265Playback === false) {
            console.warn('[mpegts] este navegador no decodifica H.265');
            if (chosen.entry?.codec === 'hevc') {
              failSource();
              return;
            }
          }
          destroyHls();
          destroyMpegts();
          const player = Mpegts.createPlayer(
            { type: 'mpegts', url: playSrc, isLive: live, cors: true },
            {
              // Un worker no resuelve «/api/…» ni manda el Referer con el que el servidor
              // abre el permiso: lo que sale de nuestro proxy se pide desde la página.
              enableWorker: !isLocalMedia(playSrc),
              isLive: live,
              enableStashBuffer: !live,
              lazyLoad: !live,
              lazyLoadMaxDuration: 6 * 60,
              seekType: 'range',
              accurateSeek: true,
              // En vivo también: sin limpieza el canal acumulaba video en RAM
              // hasta que el navegador se quedaba sin cupo.
              autoCleanupSourceBuffer: true,
              ...(live ? { autoCleanupMaxBackwardDuration: 60, autoCleanupMinBackwardDuration: 30 } : {}),
              fixAudioTimestampGap: true,
            }
          );
          mpegtsRef.current = player;
          player.on(Mpegts.Events.ERROR, type => {
            console.warn('[mpegts] error', type);
            if (canContinue()) failSource();
          });
          player.on(Mpegts.Events.LOADING_COMPLETE, () => {
            if (!canContinue()) return;
            setReady(true);
            setBuffering(false);
          });
          player.attachMediaElement(video);
          if (!live && !autoPlay && !userStartedRef.current) {
            // Este formato baja varios minutos de golpe: se espera al botón.
            clearDeadline();
            setReady(true);
            startup = {
              start() {
                startup = null;
                startupRef.current = null;
                armDeadline();
                player.load();
                player.play()?.catch?.(() => {});
              },
              dispose() {},
            };
            startupRef.current = startup;
            return;
          }
          player.load();
          setReady(true);
          setBuffering(false);
          if (wantsPlay()) player.play().catch(() => {});
          return;
        } catch (err) {
          console.warn('[mpegts] load', err);
          failSource();
          return;
        }
      }

      if (!native && isHls(playSrc, playType)) {
        if (!live) {
          clearDeadline();
          armDeadline(HLS_VOD_STARTUP_TIMEOUT);
        }
        try {
          const Hls = await loadHls().catch(() => null);
          if (!canContinue()) return;

          if (Hls?.isSupported()) {
            destroyHls();
            // URL exacta del Worker (no reescribir host). Referer vacío / vimeos.
            const cleanSrc = playSrc; // p3.vimeos.zip tal cual
            deviceTopRef.current = null;
            const deviceCap = () => (deviceTopRef.current ? hlsRef.current?.levels.indexOf(deviceTopRef.current) ?? -1 : -1);
            const hls = new Hls({
              capLevelController: capController(Hls.DefaultConfig.capLevelController, deviceCap),
              enableWorker: true,
              lowLatencyMode: false,
              startPosition: live ? -1 : (seekTargetRef.current ?? (resumePosRef.current || -1)),
              // Modo de optimización: no decodifica más resolución que la del
              // reproductor y guarda menos señal en vivo en memoria.
              capLevelToPlayerSize: liteRef.current,
              maxBufferLength: live ? (liteRef.current ? 30 : 40) : autoPlay || userStartedRef.current ? VOD_BUFFER_NORMAL : VOD_BUFFER_IDLE,
              maxMaxBufferLength: live ? (liteRef.current ? 45 : 90) : 60,
              // VOD targets seconds instead of the byte floor used by hls.js.
              maxBufferSize: live ? (liteRef.current ? 40 : 80) * 1000 * 1000 : 0,
              maxBufferHole: 0.4,
              backBufferLength: liteRef.current ? 12 : 30, // libera RAM detrás del playhead
              highBufferWatchdogPeriod: 2,
              nudgeMaxRetry: 10,
              maxStarvationDelay: 3,         // no esperar de más si el buffer se agota
              maxLoadingDelay: 3,
              // ── Carga de fragmentos ─────────────────────────────────────────────
              maxFragLookUpTolerance: 0.4,
              ...(live ? {
                fragLoadingTimeOut: 15_000,
                fragLoadingMaxRetry: 6,
                fragLoadingRetryDelay: 400,
                fragLoadingMaxRetryTimeout: 6_000,
                levelLoadingTimeOut: 12_000,
                levelLoadingMaxRetry: 3,
              } : {
                fLoader: continuityLoader(Hls.DefaultConfig.loader),
                playlistLoadPolicy: {
                  default: {
                    maxTimeToFirstByteMs: 15_000,
                    maxLoadTimeMs: 60_000,
                    timeoutRetry: HLS_VOD_RETRY,
                    errorRetry: HLS_VOD_RETRY,
                  },
                },
                fragLoadPolicy: {
                  default: {
                    maxTimeToFirstByteMs: 15_000,
                    maxLoadTimeMs: 45_000,
                    timeoutRetry: HLS_VOD_RETRY,
                    errorRetry: HLS_VOD_RETRY,
                  },
                },
              }),
              manifestLoadingTimeOut: 12_000,
              manifestLoadingMaxRetry: 3,
              // ── ABR: arranque conservador → sube calidad cuando el BW aguanta ───
              startLevel: live ? -1 : 0,
              abrEwmaDefaultEstimate: 800000, // ~0.8 Mbps inicial (evita arrancar en 1080p a ciegas)
              abrEwmaFastVoD: 3.0,
              abrEwmaSlowVoD: 9.0,
              abrEwmaFastLive: 3.0,
              abrEwmaSlowLive: 9.0,
              abrBandWidthFactor: 0.85,
              abrBandWidthUpFactor: 0.7,
              startFragPrefetch: true,
              testBandwidth: live,
              // AES-128 necesita el segmento completo para descifrarlo sin corromper los bloques.
              progressive: false,
              fetchSetup: (context, initParams) => new Request(context.url, {
                ...initParams,
                credentials: 'same-origin',
                referrerPolicy: 'same-origin'
              }),
              xhrSetup: xhr => {
                try {
                  xhr.withCredentials = false;
                } catch {
                  /* ignore */
                }
              }
            });
            hlsRef.current = hls;
            if (!live) {
              let recovering = false;
              let lastCheck = -Infinity;
              updateVodBuffer = (force = false) => {
                const details = hls.levels?.[hls.loadLevel]?.details;
                if (!startedSource || !details || details.live || video.paused || video.seeking
                    || video.ended || !Number.isFinite(video.duration)) return;
                const now = performance.now();
                if (!force && now - lastCheck < 750) return;
                lastCheck = now;
                const next = needsVodBufferReserve({
                  ahead: bufferedAhead(video.buffered, video.currentTime),
                  remaining: video.duration - video.currentTime,
                  fragment: details.targetduration || 4,
                  rate: Math.abs(video.playbackRate) || 1,
                  recovering,
                  ceiling: hls.config.maxMaxBufferLength,
                });
                if (next === recovering) return;
                recovering = next;
                hls.config.maxBufferLength = next ? VOD_BUFFER_RESERVE : VOD_BUFFER_NORMAL;
                // hls.js reads these factors for auto quality. Manual levels use neither.
                hls.config.abrBandWidthFactor = next ? 0.72 : 0.85;
                hls.config.abrBandWidthUpFactor = next ? 0.55 : 0.7;
              };
              let lastPosition = -1;
              let stuckSince = 0;
              holeTimer = window.setInterval(() => {
                if (!canContinue() || hlsRef.current !== hls || video.paused || video.seeking || video.ended) {
                  stuckSince = 0;
                  return;
                }
                const position = video.currentTime;
                // Se acabó el video anterior al segmento ausente: saltarlo y seguir cargando.
                if (pendingSkip !== null && bufferedAhead(video.buffered, position) < 0.5) {
                  const to = pendingSkip;
                  pendingSkip = null;
                  stuckSince = 0;
                  console.info('[hls] segmento ausente, salto a', to.toFixed(2));
                  video.currentTime = to;
                  hls.startLoad(to);
                  return;
                }
                if (Math.abs(position - lastPosition) > 0.01) {
                  lastPosition = position;
                  stuckSince = 0;
                  return;
                }
                const now = performance.now();
                if (!stuckSince) stuckSince = now;
                if (now - stuckSince < HOLE_STALL_MS) return;
                const target = holeJumpTarget(video.buffered, position);
                if (target === null) return;
                stuckSince = 0;
                console.info('[hls] hueco en el búfer, salto a', target.toFixed(2));
                video.currentTime = target;
              }, 500);
            }
            if (!live && !hadPlaybackRef.current) {
              startup = prepareHlsPlayback(hls, Hls.Events, video, setPreparing, () => {
                startupRef.current = null;
                video.play().catch(() => {});
              });
              startupRef.current = startup;
            }
            const deadLevels = new Set();
            let levelCount = 1;
            let busyTries = 0;
            let calmUntil = 0;
            let linkAt = Date.now();
            let renewing = false;
            // El enlace caducó: se pide otro al mismo proveedor mientras suena lo ya descargado.
            const renewExpired = async () => {
              renewing = true;
              linkAt = Date.now();
              clearDeadline();
              const fresh = await Promise.resolve(renewLink.current()).catch(() => null);
              const src = renewedUrl(fresh?.map(row => withQuality(row, chosen.entry?.height)), chosen);
              const swapped = Boolean(src) && canContinue() && await swapHlsLink(Hls, hls, src);
              renewing = false;
              if (!canContinue() || hlsRef.current !== hls) return;
              if (fresh?.length) list.splice(0, list.length, ...fresh.map(forDevice));
              if (fresh?.length && !swapped) {
                unloadSource();
                attemptRef.current = { index: 0, fallback: false };
                tryLoad(undefined, video.paused);
                return;
              }
              // Sin enlace nuevo, el siguiente fallo ya sigue el camino de siempre.
              hls.startLoad(seekTargetRef.current ?? video.currentTime);
            };
            hls.on(Hls.Events.MANIFEST_PARSED, (_, data) => {
              if (!canContinue()) return;
              levelsOver(hls.levels, chosen.entry?.max_height).forEach(level => hls.removeLevel(level));
              levelCount = hls.levels.length || data.levels.length;
              setReady(true);
              setBuffering(false);
              recoverTriesRef.current = 0;
              const found = qualityOptions(hls.levels);
              setLevels(found);
              // Empieza por la más baja, así que la respuesta llega antes de subir de calidad.
              smoothTop(hls.levels).then(top => {
                if (!top || !canContinue() || hlsRef.current !== hls) return;
                deviceTopRef.current = top;
                if (!calmUntil) hls.autoLevelCapping = deviceCap();
              });
              // La calidad que se eligió en otro canal vale también en este.
              const wanted = live && preferredOption(found, savedQuality());
              if (wanted) {
                hls.currentLevel = wanted.level;
                setQuality(wanted.level);
              }
              if (wantsPlay()) {
                if (startup) startup.start();
                else video.play().catch(() => {});
              }
            });
            // Un vídeo con varias pistas empieza por la que marque el sitio, no por la pedida.
            hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, (_, data) => {
              const track = data.audioTracks?.[pickTrack(data.audioTracks, trackLangs.current.audio)];
              if (track && track.id !== hls.audioTrack) hls.audioTrack = track.id;
            });
            hls.on(Hls.Events.SUBTITLE_TRACKS_UPDATED, (_, data) => {
              const track = data.subtitleTracks?.[pickTrack(data.subtitleTracks, trackLangs.current.subs)];
              if (track) {
                hls.subtitleTrack = track.id;
                hls.subtitleDisplay = true;
              }
            });
            hls.on(Hls.Events.LEVEL_LOADED, (_, data) => {
              if (canContinue() && data?.details && !data.details.live) setReady(true);
            });
            hls.on(Hls.Events.BUFFER_FLUSHED, () => {
              if (canContinue() && !live) syncBufferTrack(video);
            });
            hls.on(Hls.Events.FRAG_BUFFERED, () => {
              if (!canContinue()) return;
              if (!live) syncBufferTrack(video);
              updateVodBuffer?.(true);
              if (video.readyState >= 3) {
                clearDeadline();
                setBuffering(false);
              }
            });
            // Volvió a llegar vídeo: termina la espera de red.
            hls.on(Hls.Events.FRAG_LOADED, () => {
              networkWaitStart = null;
              if (calmUntil && performance.now() > calmUntil) {
                calmUntil = 0;
                hls.autoLevelCapping = deviceCap();
                hls.capLevelToPlayerSize = liteRef.current;
              }
            });
            hls.on(Hls.Events.ERROR, (_, data) => {
              if (!canContinue() || !data) return;
              const missingCode = Number(data.response?.code) || 0;
              if (renewing) return;
              if (!live && startedSource && renewLink.current && data.fatal && data.type === Hls.ErrorTypes.NETWORK_ERROR
                  && missingCode < 500 && navigator.onLine !== false && Date.now() - linkAt > LINK_OLD_MS) {
                if (video.readyState < 3) setBuffering(true);
                void renewExpired();
                return;
              }
              if (!live && startedSource && data.fatal && data.frag && Number.isFinite(data.frag.start)
                  && data.details === Hls.ErrorDetails.FRAG_LOAD_ERROR && (missingCode === 404 || missingCode === 410)) {
                // El origen ya no tiene este segmento: reintentarlo no sirve. Se sigue
                // viendo lo descargado y luego se salta, en vez de congelar la imagen.
                const now = performance.now();
                missingSegments = missingSegments.filter(at => now - at < MISSING_SEGMENT_WINDOW);
                missingSegments.push(now);
                if (missingSegments.length > MISSING_SEGMENT_LIMIT) {
                  failSource();
                  return;
                }
                pendingSkip = Math.max(pendingSkip ?? 0, data.frag.start + data.frag.duration + 0.05);
                clearDeadline();
                return;
              }
              if (live && !startedSource && missingCode === 429 && busyTries < LIVE_BUSY_TRIES) {
                // Cupo lleno por cambiar rápido de canal: se libera en segundos. El canal está
                // bien, así que se espera en vez de darlo por caído y avisar de un fallo.
                if (retryTimer !== undefined) return;
                busyTries += 1;
                clearDeadline();
                setBuffering(true);
                retryTimer = window.setTimeout(() => {
                  retryTimer = undefined;
                  if (canContinue() && hlsRef.current === hls) hls.loadSource(cleanSrc);
                }, NETWORK_RETRY_MS);
                return;
              }
              if (live && !startedSource && data.details === Hls.ErrorDetails.LEVEL_LOAD_ERROR
                  && (missingCode === 404 || missingCode === 410)) {
                // Canal caído: si ninguna calidad existe no hay nada que esperar. Antes tardaba
                // medio minuto en decirlo y la gente se iba sin que el canal se ocultara.
                deadLevels.add(data.context?.url || data.url);
                if (deadLevels.size >= levelCount) {
                  failSource();
                  return;
                }
              }
              if (!data.fatal) {
                if (data.details === 'bufferStalledError') {
                  // En automático, un canal que se corta baja un escalón y se queda ahí un rato:
                  // si vuelve a subir enseguida, se corta otra vez.
                  if (live && startedSource && hls.autoLevelEnabled && hls.loadLevel > 0) {
                    const calmer = hls.loadLevel - 1;
                    // El tope por tamaño del modo optimizado se recalcula cada segundo y borraría este.
                    hls.capLevelToPlayerSize = false;
                    hls.autoLevelCapping = calmer;
                    calmUntil = performance.now() + LIVE_CALM_MS;
                  }
                  onWaiting();
                  setBuffering(true);
                }
                return;
              }
              // Con video descargado por delante la imagen sigue: el aviso solo si se paró.
              if (video.readyState < 3) setBuffering(true);
              const network = data.type === Hls.ErrorTypes.NETWORK_ERROR;
              const media = data.type === Hls.ErrorTypes.MEDIA_ERROR;
              // Sin respuesta (status 0), 5xx o el navegador sin conexión: es la red,
              // no la fuente. Un 403/404 (permiso caducado, enlace muerto) sigue el
              // camino de siempre.
              const status = Number(data.response?.code) || 0;
              const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
              // startedSource (no playedSource): un salto en la película no debe
              // quitar la espera si la red se cae justo después.
              if (network && startedSource && !data.details?.startsWith('manifest')
                  && (offline || status === 0 || status >= 500)) {
                if (networkWaitStart === null) networkWaitStart = performance.now();
                if (performance.now() - networkWaitStart < NETWORK_WAIT_MS) {
                  clearDeadline();
                  if (retryTimer !== undefined) return;
                  retryTimer = window.setTimeout(() => {
                    retryTimer = undefined;
                    if (!canContinue() || hlsRef.current !== hls) return;
                    try {
                      hls.startLoad(seekTargetRef.current ?? video.currentTime);
                    } catch {
                      failSource();
                    }
                  }, NETWORK_RETRY_MS);
                  return;
                }
              }
              // startLoad no vuelve a pedir un manifiesto que nunca cargó.
              if (data.details?.startsWith('manifest') || recoverTriesRef.current >= 2 || (!network && !media)) {
                failSource();
                return;
              }
              if (retryTimer !== undefined) return;
              recoverTriesRef.current += 1;
              armDeadline();
              retryTimer = window.setTimeout(() => {
                retryTimer = undefined;
                if (!canContinue() || hlsRef.current !== hls) return;
                try {
                  if (media) hls.recoverMediaError();
                  else hls.startLoad(seekTargetRef.current ?? video.currentTime);
                } catch {
                  failSource();
                }
              }, 400 * recoverTriesRef.current);
            });
            hls.loadSource(cleanSrc);
            hls.attachMedia(video);
            return;
          }

          // Safari nativo
          if (video.canPlayType('application/vnd.apple.mpegurl')) {
            useNativeSource();
            return;
          }
        } catch (err) {
          console.warn('[hls] load', err);
        }
        failSource();
        return;
      }

      useNativeSource();
    };

    tryLoad(pendingNative);

    return () => {
      cancelled = true;
      disposeSource();
      destroyHls();
      destroyMpegts();
    };
  }, [key, loading, autoPlay, live, pickSrc, advance, streams, mediaRevision, syncBufferTrack]);

  useEffect(() => () => {
    const graph = audioGraphRef.current;
    audioGraphRef.current = null;
    graph?.context.close().catch(() => {});
  }, [mediaRevision]);

  // Media events
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return undefined;
    const onTime = () => {
      // Si la imagen avanza no se está cargando nada, diga lo que diga la descarga.
      if (!video.paused && !video.seeking && video.readyState >= 3) {
        bufferingRef.current = false;
        setBuffering(false);
      }
      // En vivo no se muestra avance; en lo demás basta con repintar cuando cambia
      // el segundo (o el cuarto de segundo si es corto), no en cada `timeupdate`.
      if (live || dragRef.current) return;
      const step = video.duration > 600 ? 1 : 0.25;
      setCurrent(Math.floor((video.currentTime || 0) / step) * step);
      syncBufferTrack(video);
    };
    const onMeta = () => {
      setDuration(video.duration || 0);
      setVideoHeight(standardHeight(video.videoWidth, video.videoHeight));
      if (!live) syncBufferTrack(video);
    };
    const onEmptied = () => setBufferTrack('none');
    const onPlay = () => {
      // Una sala o un minuto de los comentarios también pueden ponerlo a andar.
      if (!userStartedRef.current) beginRef.current();
      setPlaying(true);
      setBuffering(false);
      // Si estuvo pausado > 3 min, forzar reload del HLS (tokens CDN caducan)
      const pausedFor = pauseAtRef.current ? (Date.now() - pauseAtRef.current) / 1000 : 0;
      pauseAtRef.current = 0;
      if (pausedFor > 180 && hlsRef.current) {
        try {
          resumePosRef.current = video.currentTime || 0;
          recoverTriesRef.current = 0;
          hlsRef.current.startLoad();
        } catch (err) {
          console.warn('[hls] resume reload', err);
        }
      }
    };
    const onPause = () => {
      setPlaying(false);
      pauseAtRef.current = Date.now();
    };
    const onEnded = () => {
      setPlaying(false);
      setUi(true);
      setBuffering(false);
    };
    const onVol = () => {
      setMuted(video.muted);
      if (!audioGraphRef.current && video.volume !== Math.min(volumeRef.current, 1)) {
        volumeRef.current = video.volume;
        setVolume(video.volume);
      }
    };
    const onWaiting = () => { bufferingRef.current = true;  setBuffering(true); };
    const onPlaying = () => {
      hadPlaybackRef.current = true;
      outcome.current?.(true);
      recoverTriesRef.current = 0;
      bufferingRef.current = false;
      setBuffering(false);
      setPlaying(true);
    };
    const onCanPlay = () => { bufferingRef.current = false; setBuffering(false); };
    const onCanPlayThrough = () => { bufferingRef.current = false; setBuffering(false); };
    const onSeeking = () => {
      syncBufferTrack(video);
      bufferingRef.current = true;
      setBuffering(true);
    };
    const onSeeked = () => {
      if (!live) syncBufferTrack(video);
      // tras seek agresivo, si el buffer está vacío hls rellenará
      if (video.readyState >= 3) { bufferingRef.current = false; setBuffering(false); }
    };
    const onProgress = () => {
      if (!live) syncBufferTrack(video);
      // `progress` indica que el browser acaba de recibir datos: si estábamos
      // en buffering y ya hay suficiente datos (readyState HAVE_FUTURE_DATA)
      // quitamos el spinner sin esperar al evento `playing`.
      // Leemos bufferingRef.current (no el state) para evitar closure stale.
      if (bufferingRef.current && video.readyState >= 3) {
        bufferingRef.current = false;
        setBuffering(false);
      }
    };
    const onErr = () => {
      console.warn('[video] element error', video.error);
      setBuffering(false);
    };
    video.addEventListener('timeupdate', onTime);
    video.addEventListener('loadedmetadata', onMeta);
    video.addEventListener('durationchange', onMeta);
    video.addEventListener('resize', onMeta);
    video.addEventListener('play', onPlay);
    video.addEventListener('pause', onPause);
    video.addEventListener('ended', onEnded);
    video.addEventListener('volumechange', onVol);
    video.addEventListener('waiting', onWaiting);
    video.addEventListener('playing', onPlaying);
    video.addEventListener('canplay', onCanPlay);
    video.addEventListener('canplaythrough', onCanPlayThrough);
    video.addEventListener('progress', onProgress);
    video.addEventListener('emptied', onEmptied);
    video.addEventListener('seeking', onSeeking);
    video.addEventListener('seeked', onSeeked);
    video.addEventListener('error', onErr);
    return () => {
      video.removeEventListener('timeupdate', onTime);
      video.removeEventListener('loadedmetadata', onMeta);
      video.removeEventListener('durationchange', onMeta);
      video.removeEventListener('resize', onMeta);
      video.removeEventListener('play', onPlay);
      video.removeEventListener('pause', onPause);
      video.removeEventListener('ended', onEnded);
      video.removeEventListener('volumechange', onVol);
      video.removeEventListener('waiting', onWaiting);
      video.removeEventListener('playing', onPlaying);
      video.removeEventListener('canplay', onCanPlay);
      video.removeEventListener('canplaythrough', onCanPlayThrough);
      video.removeEventListener('progress', onProgress);
      video.removeEventListener('emptied', onEmptied);
      video.removeEventListener('seeking', onSeeking);
      video.removeEventListener('seeked', onSeeked);
      video.removeEventListener('error', onErr);
    };
  }, [live, mediaRevision, syncBufferTrack]);

  // Al volver de una pausa larga, un canal se quedaba quieto en un minuto que ya no existe.
  useEffect(() => {
    if (!live) return undefined;
    let lastPosition = -1;
    let stuckSince = 0;
    const timer = window.setInterval(() => {
      const video = videoRef.current;
      if (!video || video.paused || video.seeking || video.ended || Math.abs(video.currentTime - lastPosition) > 0.01) {
        lastPosition = video && !video.paused ? video.currentTime : -1;
        stuckSince = 0;
        return;
      }
      const now = performance.now();
      if (!stuckSince) stuckSince = now;
      if (now - stuckSince < HOLE_STALL_MS) return;
      const target = liveResumeTarget(video.buffered, video.currentTime);
      if (target === null) return;
      stuckSince = 0;
      video.currentTime = target;
    }, 500);
    return () => window.clearInterval(timer);
  }, [live]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const gain = audioGraphRef.current?.gain;
    v.volume = gain ? 1 : Math.min(volume, 1);
    v.muted = muted;
    if (gain) gain.gain.value = muted ? 0 : volume;
  }, [volume, muted, mediaRevision]);

  // Minutos de los comentarios (22:17): saltan sin recargar la página.
  useEffect(() => {
    const onSeek = event => {
      const v = videoRef.current;
      const want = Number(event.detail?.seconds);
      if (!v || !Number.isFinite(want) || want < 0) return;
      if (castingRef.current) {
        castControls.seek(want);
        event.preventDefault();
        return;
      }
      const max = Number.isFinite(v.duration) && v.duration > 0 ? Math.max(0, v.duration - 1) : want;
      seekTo(Math.min(want, max));
      v.play?.().catch(() => {});
      rootRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      event.preventDefault();
    };
    window.addEventListener('kinora:seek', onSeek);
    return () => window.removeEventListener('kinora:seek', onSeek);
  }, [seekTo]);

  // ── Visibilidad de controles ──────────────────────────────────────────
  // El temporizador anterior se creaba con un `playing` viejo (antes de dar
  // play), así que en pantalla completa nunca se ocultaban. Ahora el cierre
  // depende del estado real y se reinicia con cada movimiento.
  const clearHide = useCallback(() => {
    window.clearTimeout(hideTimer.current);
    hideTimer.current = 0;
  }, []);

  const armHide = useCallback(
    (delay = 3000) => {
      clearHide();
      if (!playingRef.current || panel) return;
      hideTimer.current = window.setTimeout(() => {
        // Con el ratón parado sobre los botones o la línea de tiempo no se le quitan de debajo.
        if (dragRef.current || (mouseRef.current.active
          && rootRef.current?.querySelector('.stream-player__ctl > :hover, .stream-player__top:hover'))) return;
        setUi(false);
      }, delay);
    },
    [clearHide, panel]
  );

  const showUi = useCallback(() => {
    setUi(true);
    armHide();
  }, [armHide]);

  useEffect(() => {
    if (!playing || panel || adPhase === 'ad') {
      clearHide();
      setUi(true);
      return undefined;
    }
    armHide();
    return clearHide;
  }, [playing, panel, adPhase, armHide, clearHide]);

  useEffect(() => () => {
    clearHide();
    window.clearTimeout(singleTapRef.current);
    window.clearTimeout(flashTimerRef.current);
  }, [clearHide]);

  const toggle = useCallback(() => {
    if (castingRef.current) {
      castControls.toggle();
      return;
    }
    const v = videoRef.current;
    if (!v || (!autoPlay && !userStartedRef.current)) return;
    if (!v.paused) v.pause();
    else if (startupRef.current) {
      if (userStartedRef.current) startupRef.current.start();
    } else v.play().catch(() => {});
  }, [autoPlay]);

  const seekBy = useCallback(
    delta => {
      if (castingRef.current) {
        castControls.seek(castingRef.current.time + delta);
        return;
      }
      const v = videoRef.current;
      if (!v) return;
      const max = Number.isFinite(v.duration) ? v.duration : Infinity;
      seekTo(Math.min(max, Math.max(0, (seekTargetRef.current ?? v.currentTime) + delta)));
    },
    [seekTo]
  );

  const flashVolume = useCallback((level, message) => {
    setFlash({ volume: level, message });
    window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => setFlash(null), message ? 2200 : 720);
  }, []);

  const changeVolume = useCallback((requested, showFlash = false) => {
    const video = videoRef.current;
    if (!video) return;
    let next = Math.min(MAX_VOLUME, Math.max(0, requested));
    let message;
    const canBoost = () => isLocalMedia(video.getAttribute('src') || video.currentSrc);
    if (next > 0 && !audioGraphRef.current) {
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (Audio && canBoost()) {
        let context;
        try {
          context = new Audio();
          const graph = { context, gain: null };
          audioGraphRef.current = graph;
          context.resume().then(() => {
            if (audioGraphRef.current !== graph) return;
            if (!canBoost()) throw new Error('Media source changed');
            const gain = context.createGain();
            gain.gain.value = video.muted ? 0 : volumeRef.current;
            gain.connect(context.destination);
            context.createMediaElementSource(video).connect(gain);
            graph.gain = gain;
            video.volume = 1;
          }).catch(() => {
            if (audioGraphRef.current !== graph) return;
            audioGraphRef.current = null;
            context.close().catch(() => {});
            if (volumeRef.current > 1) {
              volumeRef.current = 1;
              setVolume(1);
              flashVolume(1, t('player.boostUnavailable'));
            }
          });
        } catch {
          audioGraphRef.current = null;
          context?.close().catch(() => {});
        }
      }
      if (next > 1 && !audioGraphRef.current) {
        next = 1;
        message = t('player.boostUnavailable');
      }
    }
    const graph = audioGraphRef.current;
    if (graph?.gain && graph.context.state !== 'running') graph.context.resume().catch(() => {});
    volumeRef.current = next;
    setVolume(next);
    setMuted(next === 0);
    if (message || showFlash) flashVolume(next, message);
  }, [flashVolume, t]);

  const nudgeVolume = useCallback(delta => {
    if (castingRef.current) {
      castControls.volume(castingRef.current.volume + delta);
      return;
    }
    changeVolume((videoRef.current?.muted ? 0 : volumeRef.current) + delta, true);
  }, [changeVolume]);

  const barPosition = e => {
    const bar = barRef.current;
    const rect = bar.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)) * duration;
  };
  const onBarDown = e => {
    if (!barRef.current || !duration) return;
    dragRef.current = true;
    setBufferTrack('none');
    e.currentTarget.setPointerCapture?.(e.pointerId);
    setCurrent(barPosition(e));
  };

  const onBarMove = e => {
    if (!dragRef.current) return;
    setCurrent(barPosition(e));
  };

  const onBarUp = e => {
    if (!dragRef.current) return;
    dragRef.current = false;
    seekTo(barPosition(e));
    barRef.current?.releasePointerCapture?.(e.pointerId);
  };

  const toggleFull = async () => {
    const root = rootRef.current;
    const video = videoRef.current;
    if (!root) return;
    try {
      if (document.fullscreenElement || document.webkitFullscreenElement) {
        await (document.exitFullscreen?.() || document.webkitExitFullscreen?.());
        setFull(false);
      } else if (root.requestFullscreen) {
        await root.requestFullscreen();
        setFull(true);
      } else if (tvMode && root.webkitRequestFullscreen) {
        root.webkitRequestFullscreen();
        setFull(true);
      } else if (video?.webkitEnterFullscreen) {
        video.webkitEnterFullscreen();
        setFull(true);
      }
    } catch {
      /* el navegador puede bloquear la petición */
    }
  };

  useEffect(() => {
    const onFs = () => setFull(Boolean(document.fullscreenElement || document.webkitFullscreenElement));
    document.addEventListener('fullscreenchange', onFs);
    document.addEventListener('webkitfullscreenchange', onFs);
    return () => {
      document.removeEventListener('fullscreenchange', onFs);
      document.removeEventListener('webkitfullscreenchange', onFs);
    };
  }, []);

  const applyVariant = height => {
    if (height !== variants.height) reloadSourceRef.current?.(height);
  };

  const applyQuality = level => {
    const hls = hlsRef.current;
    if (hls) {
      hls.autoLevelCapping = deviceTopRef.current ? hls.levels.indexOf(deviceTopRef.current) : -1;
      hls.currentLevel = level;
    }
    setQuality(level);
    if (live) saveQuality(levels.find(entry => entry.level === level)?.height || 0);
  };

  const closePanel = useCallback((restoreFocus = false) => {
    if (restoreFocus) ({ volume: mobileVolumeRef, providers: cloudRef }[panel] || settingsRef).current?.focus();
    setPanel(null);
  }, [panel]);

  // Con la portada de «Reproducir» en pantalla, el botón del control empieza el video.
  const gateRef = useRef(null);

  // ── Teclado (solo con el reproductor activo o a pantalla completa) ──
  useEffect(() => {
    const onKey = event => {
      if (event.defaultPrevented || locked) return;
      // Botones de reproducción del control: sirven aunque el foco esté en otra parte de la página.
      const command = tvMode && !isTyping(event.target) && mediaCommand(event);
      if (command && videoRef.current && !command.startsWith('ch')) {
        const paused = videoRef.current.paused;
        event.preventDefault();
        if (command === 'rewind' || command === 'forward') seekBy(command === 'forward' ? 10 : -10);
        else if (command === 'volup' || command === 'voldown') nudgeVolume(command === 'volup' ? 0.05 : -0.05);
        else if (command === 'mute') setMuted(value => !value);
        else if (gateRef.current && command !== 'pause') gateRef.current();
        else if (command === 'playpause' || paused === (command === 'play')) toggle();
        showUi();
        return;
      }
      const root = rootRef.current;
      const inside = root && (root.contains(document.activeElement) || hoveringRef.current);
      if (!inside && !document.fullscreenElement) return;
      const video = videoRef.current;
      if (!video) return;
      const key = (event.key || '').toLowerCase();
      if (panel && key === 'escape' && !tvMode) {
        event.preventDefault();
        closePanel(true);
        return;
      }
      if (isTyping(event.target) || (key === ' ' && event.target.closest?.('button'))) return;
      if (tvMode && (key.startsWith('arrow') || (event.keyCode >= 37 && event.keyCode <= 40))) return;

      if (key === ' ' || key === 'k') {
        event.preventDefault();
        toggle();
        showUi();
      } else if (key === 'j') {
        event.preventDefault();
        seekBy(-5);
        showUi();
      } else if (key === 'l') {
        event.preventDefault();
        seekBy(5);
        showUi();
      } else if (key === 'arrowleft') {
        event.preventDefault();
        seekBy(-5);
        showUi();
      } else if (key === 'arrowright') {
        event.preventDefault();
        seekBy(5);
        showUi();
      } else if (key === 'arrowup') {
        event.preventDefault();
        nudgeVolume(0.05);
        showUi();
      } else if (key === 'arrowdown') {
        event.preventDefault();
        nudgeVolume(-0.05);
        showUi();
      } else if (key === 'm') {
        event.preventDefault();
        setMuted(value => !value);
        showUi();
      } else if (key === 'f') {
        event.preventDefault();
        toggleFull();
      } else if (key === 'c' && canSubs) {
        event.preventDefault();
        setPanel(value => value === 'subtitles' ? null : 'subtitles');
        showUi();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [canSubs, closePanel, locked, nudgeVolume, panel, seekBy, showUi, toggle, tvMode]);

  // Toques en el vídeo:
  //  · primero, con los controles ocultos → los muestra (no pausa).
  //  · siguiente, ya visibles → reproduce/pausa.
  //  · doble toque (< 330 ms) → ±10 s, sin revelar los controles.
  // En escritorio el hover ya los muestra, así que el clic pausa como siempre.
  const onSurfaceClick = event => {
    if (event.target.closest('button, input, a')) return;
    if (locked) {
      showUi();
      return;
    }
    if (panel) {
      closePanel();
      return;
    }
    if (showGate) {
      startPlayback();
      return;
    }
    const now = performance.now();
    const last = tapRef.current;
    const isDouble = now - last.time < 330 && Math.abs(event.clientX - last.x) < 80;

    if (isDouble) {
      window.clearTimeout(singleTapRef.current);
      tapRef.current = { time: 0, x: 0 };
      const rect = event.currentTarget.getBoundingClientRect();
      const ratio = (event.clientX - rect.left) / rect.width;
      if (duration) {
        seekBy(ratio < 0.5 ? -10 : 10);
        setUi(false);
        clearHide();
      }
      return;
    }

    tapRef.current = { time: now, x: event.clientX };
    window.clearTimeout(singleTapRef.current);
    const wasVisible = surfaceVisibleRef.current;
    singleTapRef.current = window.setTimeout(() => {
      if (wasVisible) toggle();
      else {
        setUi(true);
        armHide();
      }
    }, 220);
  };

  const onSurfaceDown = event => {
    if (locked || panel || event.target.closest('button, input, a')) return;
    const now = performance.now();
    if (now - tapRef.current.time < 330) {
      // Segundo toque del doble toque: el clic decide (saltar y ocultar).
      return;
    }
    // Se guarda cómo estaban los controles ANTES de este toque. Si estaban
    // ocultos no se muestran aún: así el primer toque de un doble toque no
    // hace parpadear los botones. El clic los revela 220 ms después.
    surfaceVisibleRef.current = uiRef.current;
    if (surfaceVisibleRef.current) showUi();
  };

  const clearSubTrack = useCallback(() => {
    const video = videoRef.current;
    if (video) {
      Array.from(video.querySelectorAll('track[data-kinora]')).forEach(el => el.remove());
      Array.from(video.textTracks || []).forEach(tr => {
        try {
          tr.mode = 'disabled';
        } catch {
          /* */
        }
      });
    }
    if (subUrlRef.current) {
      URL.revokeObjectURL(subUrlRef.current);
      subUrlRef.current = null;
    }
  }, []);

  const loadSubList = useCallback(async () => {
    if (!canSubs) return [];
    setSubLoading(true);
    setSubError('');
    try {
      const q = new URLSearchParams();
      if (tmdbId) q.set('id', String(tmdbId));
      if (imdbId) q.set('imdb', String(imdbId));
      q.set('media', mediaType === 'tv' ? 'tv' : 'movie');
      if (mediaType === 'tv') {
        if (season != null) q.set('season', String(season));
        if (episode != null) q.set('episode', String(episode));
      }
      // Preferir ES latino / ES / EN / PT
      q.set('lang', 'es,es-MX,es-ES,en,pt-BR,pt-PT,fr,it,de,ja,ko');
      const r = await fetch(`/api/subs?${q}`);
      const data = await r.json();
      if (!data?.ok) {
        setSubError(data?.error || t('player.searchSubsError'));
        setSubList([]);
      } else {
        setSubList(data.subs || []);
        if (!(data.subs || []).length) setSubError(t('player.noSubs'));
        return data.subs || [];
      }
    } catch (err) {
      setSubError(err?.message || t('player.searchSubsError'));
      setSubList([]);
    } finally {
      setSubLoading(false);
    }
    return [];
  }, [canSubs, tmdbId, imdbId, mediaType, season, episode, t]);

  const attachVtt = useCallback(
    (text, sub) => {
      const video = videoRef.current;
      if (!video) return;
      clearSubTrack();
      const blob = new Blob([text], { type: 'text/vtt' });
      const url = URL.createObjectURL(blob);
      subUrlRef.current = url;
      const track = document.createElement('track');
      track.kind = 'subtitles';
      track.label = sub.label || sub.language || 'Subs';
      track.srclang = (sub.language || 'es').slice(0, 8);
      track.src = url;
      track.default = true;
      track.setAttribute('data-kinora', '1');
      video.appendChild(track);
      const enable = () => {
        const tracks = video.textTracks;
        for (let i = 0; i < tracks.length; i++) {
          tracks[i].mode = i === tracks.length - 1 ? 'showing' : 'disabled';
        }
      };
      track.addEventListener('load', enable);
      setTimeout(enable, 200);
      setActiveSub(sub);
    },
    [clearSubTrack]
  );

  const applySub = useCallback(
    async sub => {
      const video = videoRef.current;
      if (!video || !sub?.file_id) return;
      setSubLoading(true);
      setSubError('');
      try {
        const cached = getCachedSub(sub.file_id);
        if (cached?.vtt) {
          attachVtt(cached.vtt, sub);
          return;
        }
        const r = await fetch(`/api/subs/download?file_id=${sub.file_id}`);
        if (!r.ok) {
          const err = await r.json().catch(() => ({}));
          throw new Error(err.error || `HTTP ${r.status}`);
        }
        const text = await r.text();
        setCachedSub(sub.file_id, {
          vtt: text,
          label: sub.label,
          language: sub.language
        });
        attachVtt(text, sub);
      } catch {
        setSubError(t('player.searchSubsError'));
      } finally {
        setSubLoading(false);
      }
    },
    [attachVtt, t]
  );

  // Audio original: sus subtítulos se ponen solos, una vez por título y episodio.
  const autoSubsRef = useRef('');
  useEffect(() => {
    if (!externalSubs || !subsLang) return undefined;
    // Al pedir otro idioma se van con el audio que acompañaban.
    return () => {
      autoSubsRef.current = '';
      clearSubTrack();
      setActiveSub(null);
      setSubError('');
    };
  }, [externalSubs, subsLang, clearSubTrack]);
  useEffect(() => {
    if (!externalSubs || !subsLang || !ready || !canSubs) return undefined;
    const title = [tmdbId, imdbId, season, episode, subsLang].join('|');
    if (autoSubsRef.current === title) return undefined;
    autoSubsRef.current = title;
    let cancelled = false;
    loadSubList().then(subs => {
      const best = cancelled ? null : pickSubtitle(subs, subsLang);
      if (best) applySub(best);
    });
    return () => {
      cancelled = true;
      // Interrumpido a medias (cambio de fuente): el siguiente intento vale.
      if (!subUrlRef.current) autoSubsRef.current = '';
    };
  }, [externalSubs, subsLang, ready, canSubs, tmdbId, imdbId, season, episode, loadSubList, applySub]);

  const disableSubs = useCallback(() => {
    clearSubTrack();
    setActiveSub(null);
  }, [clearSubTrack]);

  // Al cambiar de título / episodio, limpiar pista y estado de play/ad.
  // NO depende de `key` (URLs del stream): si no, al resolver el HLS se resetea
  // userStarted y desaparecen la barra y los controles.
  useEffect(() => {
    clearSubTrack();
    setActiveSub(null);
    setSubList([]);
    setSubError('');
    setPanel(null);
    setLocked(false);
    setUserStarted(false);
    userStartedRef.current = false;
    setAdPhase(null);
    setAdLeft(7);
    window.clearInterval(adTimerRef.current);
  }, [tmdbId, imdbId, mediaType, season, episode, clearSubTrack]);

  useEffect(() => {
    if (panel === 'subtitles' && !subList.length && !subLoading && !subError) loadSubList();
  }, [panel, subList.length, subLoading, subError, loadSubList]);

  useEffect(() => {
    if (!panel) return undefined;
    const root = panelRef.current;
    // Se entra por la opción activa y, al volver a los ajustes, por la fila de la que se venía.
    (root?.querySelector(`[data-panel-item="${lastPanelRef.current}"]:not(:disabled)`)
      || root?.querySelector('[aria-pressed="true"]')
      || root?.querySelector('button:not(:disabled), input'))?.focus();
    lastPanelRef.current = panel;
    const onDown = event => {
      if (event.target !== videoRef.current && !panelRef.current?.contains(event.target) && !settingsRef.current?.contains(event.target) &&
          !cloudRef.current?.contains(event.target) && !mobileVolumeRef.current?.contains(event.target)) closePanel();
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [panel, closePanel]);

  // El aviso acompaña los primeros segundos; un fallo de los subtítulos lo reemplaza.
  const subsFailed = Boolean(externalSubs && subError && !activeSub);
  const [noticeOn, setNoticeOn] = useState(false);
  useEffect(() => {
    if (!userStarted || !ready || !(notice || subsFailed)) return undefined;
    setNoticeOn(true);
    const timer = window.setTimeout(() => setNoticeOn(false), 7000);
    return () => {
      window.clearTimeout(timer);
      setNoticeOn(false);
    };
  }, [userStarted, ready, notice, subsFailed]);

  const pct = duration > 0 ? (current / duration) * 100 : 0;
  const showError = !loading && ((!streams?.length && !onRequestStreams) || failedSource === key);
  const showGate = !userStarted && !showError && !loadingText && adPhase !== 'ad';
  const showAd = adPhase === 'ad' && !userStarted && !showError;
  const volumePct = muted ? 0 : Math.round(volume * 100 / MAX_VOLUME);
  // Con una sola calidad no hay nada que elegir: se dice cuál es, si el video ya la dio.
  const onlyQuality = levels.length <= 1
    ? levels[0]?.label || (videoHeight || variants.height ? `${videoHeight || variants.height}p` : '') : '';
  // O las trae la lista del video (y se puede dejar en automático) o van en enlaces aparte.
  const byLink = levels.length <= 1 && variants.options.length > 1;
  const qualityChoices = byLink
    ? variants.options.map(({ label, height }) => ({
      label, id: height, active: height === variants.height, choose: () => applyVariant(height)
    }))
    : [{ label: t('player.auto'), level: -1 }, ...(levels.length > 1 ? levels : [])].map(({ label, level }) => ({
      label, id: level, active: quality === level, choose: () => applyQuality(level)
    }));
  const qualityLabel = byLink
    ? qualityChoices.find(choice => choice.active)?.label || onlyQuality
    : onlyQuality || levels.find(entry => entry.level === quality)?.label || t('player.auto');
  const settingsOpen = Boolean(panel && panel !== 'volume' && panel !== 'providers');
  const languageOptions = (availableLangs?.length ? availableLangs : DEFAULT_AUDIO_LANGS).map(row => {
    const code = row.code || row;
    return { code, label: row.label_es || row.label_en || (row.labelKey ? t(row.labelKey) : labelForLang(code, t)) };
  });
  const settingsItems = [
    { id: 'language', label: t('player.langAudio'), icon: Languages, available: Boolean(onAudioLangChange) },
    { id: 'subtitles', label: t('player.subtitles'), icon: Captions, available: canSubs },
    { id: 'resolution', label: t('player.resolution'), icon: Monitor, available: true },
  ];
  const settingsTitle = settingsItems.find(item => item.id === panel)?.label;
  const panelTitle = settingsTitle || t({ volume: 'player.volume', providers: 'player.providers' }[panel] || 'player.settings');
  const showCloud = Boolean(onSelectProvider);
  const showCast = !tvMode && !cast.unsupported && castSupported();
  const activeProviderLabel = providers.find(entry => entry.id === activeProvider)?.label;
  const activeProviderIndex = providers.findIndex(entry => entry.id === activeProvider);
  const volumeIcon = muted || volume === 0 ? <VolumeX size={17} /> : <Volume2 size={17} />;
  const volumeSlider = (
    <input
      className="stream-player__range"
      type="range"
      min={0}
      max={MAX_VOLUME}
      step={0.05}
      value={muted ? 0 : volume}
      style={{ '--sp-vol': `${volumePct}%` }}
      onChange={event => changeVolume(Number(event.target.value))}
      aria-label={t('player.volume')}
    />
  );

  const toggleLock = () => {
    window.clearTimeout(singleTapRef.current);
    tapRef.current = { time: 0, x: 0 };
    dragRef.current = false;
    closePanel();
    setLocked(!locked);
    setUi(true);
    requestAnimationFrame(() => (locked ? lockRef : unlockRef).current?.focus({ preventScroll: true }));
  };

  beginRef.current = () => {
    userStartedRef.current = true;
    setUserStarted(true);
    if (!live && hlsRef.current) hlsRef.current.config.maxBufferLength = VOD_BUFFER_NORMAL;
    onRequestStreams?.();
  };

  const finishAdAndPlay = () => {
    if (tvMode && rootRef.current?.contains(document.activeElement)) {
      rootRef.current.focus({ preventScroll: true });
    }
    window.clearInterval(adTimerRef.current);
    if (adVideoRef.current) {
      try {
        adVideoRef.current.pause();
      } catch {
        /* el nodo puede estar ya desmontado */
      }
    }
    setAdPhase(null);
    beginRef.current();
    // Si la fuente todavía está pendiente, su carga usará userStartedRef.
    if (startupRef.current) startupRef.current.start();
    else if (!loading && streams?.length && videoRef.current?.getAttribute('src')) {
      videoRef.current.play().catch(() => {});
    }
  };

  const startPlayback = () => {
    // Siempre se puede pulsar: anuncio 7s (saltar al final).
    // Sin tag VAST configurado no hay anuncio que mostrar: arranca directo.
    if (userStarted || adPhase === 'ad') return;
    if (!PREROLL_VAST) {
      finishAdAndPlay();
      return;
    }
    if (tvMode && rootRef.current?.contains(document.activeElement)) {
      rootRef.current.focus({ preventScroll: true });
    }
    setAdPhase('ad');
    setAdLeft(7);
    window.clearInterval(adTimerRef.current);
    adTimerRef.current = window.setInterval(() => {
      setAdLeft(n => {
        if (n <= 1) {
          window.clearInterval(adTimerRef.current);
          return 0;
        }
        return n - 1;
      });
    }, 1000);
  };
  gateRef.current = showGate ? startPlayback : null;

  useEffect(() => () => window.clearInterval(adTimerRef.current), []);

  useEffect(() => {
    if (startImmediately) finishAdAndPlay();
    // Solo al montar: cada canal monta su propio reproductor.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Preroll: se pide el VAST mientras corre la cuenta de 7 s. Con
  // consentimiento de publicidad (Política §8); sin él queda el marcador.
  useEffect(() => {
    if (adPhase !== 'ad') return undefined;
    if (!PREROLL_VAST) {
      setAdStatus('empty');
      return undefined;
    }
    if (!canShowPersonalizedAds()) {
      setAdStatus('empty');
      return undefined;
    }

    const controller = new AbortController();
    let alive = true;
    setAdStatus('loading');

    loadVastPreroll({ signal: controller.signal, viewportWidth: window.innerWidth })
      .then(ad => {
        if (!alive) return;
        setPreroll(ad);
        setAdStatus('ready');
        fireAdPixel(ad.impression);
      })
      .catch(error => {
        if (!alive || error?.name === 'AbortError') return;
        console.info('[ads] preroll sin relleno:', error?.message || error);
        setPreroll(null);
        setAdStatus('empty');
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [adPhase]);

  // El clic que abrió el anuncio cuenta como gesto: se intenta con sonido y,
  // si el navegador lo bloquea, se cae a silenciado antes de darlo por perdido.
  useEffect(() => {
    if (!preroll?.mediaUrl) return undefined;
    const video = adVideoRef.current;
    if (!video) return undefined;
    const attempt = video.play();
    attempt?.catch?.(() => {
      video.muted = true;
      video.play().catch(() => {});
    });
    return undefined;
  }, [preroll?.mediaUrl]);

  // "Cambiar de proveedor": el backend busca otro servidor con el mismo idioma.
  // Nunca se toca el vídeo en curso: si no hay reemplazo, la reproducción sigue
  // y solo aparece un aviso discreto en rojo.
  const switchProvider = useCallback(async (selection) => {
    const selectSaved = typeof selection === 'function';
    const change = selectSaved ? selection : onSwitchProvider;
    if (typeof change !== 'function' || switchingProvider) return;
    const video = videoRef.current;
    const pos = video?.currentTime || 0;
    if (pos > 1) resumePosRef.current = pos;
    setSwitchingProvider(true);
    window.clearTimeout(providerNoteTimer.current);
    setProviderNote('');
    let ok = false;
    try {
      ok = Boolean(await change());
    } catch (error) {
      console.warn('[player] cambiar proveedor falló', error);
      ok = false;
    } finally {
      setSwitchingProvider(false);
    }
    if (!ok) {
      setProviderNote(t(selectSaved ? 'player.sourcesUnplayable' : 'player.noMoreProviders'));
      providerNoteTimer.current = window.setTimeout(() => setProviderNote(''), 6000);
    }
  }, [onSwitchProvider, switchingProvider, t]);

  useEffect(() => () => window.clearTimeout(providerNoteTimer.current), []);

  useEffect(() => {
    if (panel === 'providers') prepareSwitch.current?.();
  }, [panel]);

  const noteCastError = useCallback(error => {
    console.warn('[cast]', error?.message || error);
    setProviderNote(t({
      cast_unsupported: 'player.castUnsupported',
      receiver_unavailable: 'player.castNoDevices',
    }[error?.message] || 'player.castError'));
    window.clearTimeout(providerNoteTimer.current);
    providerNoteTimer.current = window.setTimeout(() => setProviderNote(''), 6000);
  }, [t]);

  // Al conectar una TV, o al empezar otro título con ella conectada, se envía.
  useEffect(() => {
    castWantedRef.current = cast.connected && userStarted && !castingRef.current;
  }, [cast.connected, userStarted, castTag, castRequest]);

  useEffect(() => {
    const video = videoRef.current;
    if (!castWantedRef.current || !cast.connected || !ready || !video || !streams?.length || casting) return;
    castWantedRef.current = false;
    const entry = pickSrc(streams)?.entry;
    const details = hlsRef.current?.levels?.find(level => level.details)?.details;
    video.dataset.casting = '1';
    video.pause();
    setCastSending(true);
    loadOnCast({
      entry,
      tag: castTag,
      title,
      poster,
      live,
      time: video.currentTime || resumePosRef.current,
      fmp4: Boolean(details?.fragments?.some(fragment => fragment.initSegment)),
      subtitle: activeSub,
    }).catch(error => {
      delete video.dataset.casting;
      noteCastError(error);
      video.play().catch(() => {});
    }).finally(() => setCastSending(false));
  }, [cast.connected, casting, castTag, ready, streams, title, poster, live, activeSub, userStarted, castRequest, pickSrc, noteCastError]);

  // Mientras se ve en la TV, el video de la página no suena ni avanza; al terminar
  // la transmisión se queda en el mismo minuto.
  const isCasting = Boolean(casting);
  useEffect(() => {
    const video = videoRef.current;
    if (!isCasting || !video) return undefined;
    const hold = () => video.pause();
    video.dataset.casting = '1';
    hold();
    video.addEventListener('play', hold);
    return () => {
      video.removeEventListener('play', hold);
      delete video.dataset.casting;
      const position = castPositionRef.current;
      castPositionRef.current = null;
      if (!live && position > 0) seekTo(position);
    };
  }, [isCasting, live, mediaRevision, seekTo]);

  useEffect(() => {
    if (!casting || live || !(casting.time > 0)) return;
    castPositionRef.current = casting.time;
    if (casting.time < 5 || Math.abs(casting.time - lastSavedRef.current) < 5) return;
    lastSavedRef.current = casting.time;
    onProgressRef.current?.(casting.time, casting.duration);
  }, [casting, live]);

  const onCastClick = () => {
    // Con la TV ya conectada (terminó o falló lo anterior) basta con enviar otra vez.
    if (cast.connected) setCastRequest(value => value + 1);
    else {
      setCastSending(true);
      connectCast().catch(noteCastError).finally(() => setCastSending(false));
    }
  };

  const surfaceHandlers = {
    onPointerDown: onSurfaceDown,
    onClick: onSurfaceClick
  };

  return (
    <div
      ref={rootRef}
      className={`stream-player ${ui || !playing || showGate || showAd ? 'stream-player--ui' : ''}${full ? ' is-full' : ''}${live ? ' stream-player--live' : ''}`}
      onPointerEnter={() => {
        hoveringRef.current = true;
      }}
      onPointerMove={event => {
        hoveringRef.current = true;
        const mouse = event.pointerType === 'mouse';
        // Al ocultarse los controles el navegador repite el movimiento sin que la mano se mueva.
        if (mouse && event.screenX === mouseRef.current.x && event.screenY === mouseRef.current.y) return;
        mouseRef.current = mouse ? { x: event.screenX, y: event.screenY, active: true } : { x: -1, y: -1, active: false };
        showUi();
      }}
      onPointerLeave={event => {
        hoveringRef.current = false;
        if (event.pointerType !== 'mouse') return;
        mouseRef.current = { x: -1, y: -1, active: false };
        armHide(250);
      }}
      tabIndex={tvMode ? 0 : -1}
      data-tv-start={tvMode ? '' : undefined}
      data-tv-focus-key="player"
      onFocus={tvMode ? showUi : undefined}
      onKeyDown={tvMode ? event => {
        if (event.target !== event.currentTarget ||
          !(['Enter', 'OK', 'Select'].includes(event.key) || event.keyCode === 13)) return;
        if (showGate) {
          event.preventDefault();
          if (!event.repeat) startPlayback();
          return;
        }
        const control = event.currentTarget.querySelector(
          '.stream-player__unlock, .stream-player__ad-skip:not(:disabled), .stream-player__ctl button:not(:disabled)'
        );
        if (control) {
          event.preventDefault();
          control.focus();
        }
      } : undefined}
    >
      <Psalm91 />
      <video key={mediaRevision} ref={videoRef} className="stream-player__video" playsInline preload={live || autoPlay || userStarted ? 'auto' : 'metadata'} poster={poster || undefined} {...surfaceHandlers} />

      {providerNote ? (
        <p className="stream-player__provider-note" role="status">
          {providerNote}
        </p>
      ) : null}

      {showError && !locked ? (
        <div className="stream-player__msg stream-player__msg--with-lang" role="status">
          <p>{failedSource === key && streams?.length
            ? t('player.playbackError')
            : emptyText || t('player.unavailable')}</p>
          {onReResolve ? (
            <button type="button" className="stream-player__btn" onClick={() => {
              reResolveTriesRef.current = 0;
              Promise.resolve(onReResolve({ reason: 'manual' })).catch(() => {});
            }}>
              {t('title.retry')}
            </button>
          ) : null}
          {typeof onAudioLangChange === 'function' ? (
            <div className="stream-player__msg-lang">
              <p className="stream-player__menu-label">{t('player.langAudio')}</p>
              <div className="stream-player__msg-lang-list" role="menu">
                {((availableLangs && availableLangs.length) ? availableLangs : DEFAULT_AUDIO_LANGS).map(row => {
                  const code = row.code || row;
                  let label = row.label_es || row.label_en || '';
                  if (!label && row.labelKey) {
                    try { label = t(row.labelKey); } catch { label = ''; }
                  }
                  if (!label) {
                    const map = {
                      'es-MX': 'player.langEsMx',
                      'es-ES': 'player.langEsEs',
                      en: 'player.langEn',
                      fr: 'player.langFr',
                      'pt-BR': 'player.langPtBr',
                      sub: 'player.langSub',
                    };
                    label = map[code] ? t(map[code]) : String(code);
                  }
                  return (
                    <button
                      key={code}
                      type="button"
                      role="menuitem"
                      className={`stream-player__menu-item ${audioLang === code ? 'is-active' : ''}`}
                      onClick={() => {
                        if (code !== audioLang && onAudioLangChange) onAudioLangChange(code);
                      }}
                    >
                      <span>{label}</span>
                      {audioLang === code ? <Check size={13} /> : null}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {showGate ? (
        <div className="stream-player__gate">
          {poster ? (
            <div className="stream-player__gate-bg" style={{ backgroundImage: `url(${poster})` }} aria-hidden />
          ) : null}
          <div className="stream-player__gate-veil" aria-hidden />
          <button type="button" className="stream-player__gate-play" onClick={startPlayback}>
            {t('player.play')}
          </button>
          <p className="stream-player__verse" lang="es">
            <span className="stream-player__verse-text">“{verse.text}”</span>
            <span className="stream-player__verse-ref">— {verse.ref}</span>
          </p>
        </div>
      ) : null}

      {showAd ? (
        <div className="stream-player__ad" role="dialog" aria-label={t('player.ad')}>
          <div className="stream-player__ad-card">
            <p className="stream-player__ad-label">{t('player.ad')}</p>
            {/* Preroll VAST (HilltopAds): se reproduce dentro del player y la
                cuenta de 7 s es la que habilita el botón de saltar. */}
            <div className="stream-player__ad-slot" id="kinora-preroll-ad">
              {preroll?.mediaUrl ? (
                <a
                  className="stream-player__ad-media"
                  href={preroll.clickThrough || undefined}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={t('player.ad')}
                  onClick={event => {
                    if (!preroll.clickThrough) event.preventDefault();
                  }}
                >
                  <video
                    ref={adVideoRef}
                    className="stream-player__ad-video"
                    src={preroll.mediaUrl}
                    autoPlay
                    playsInline
                    preload="auto"
                    onEnded={finishAdAndPlay}
                  />
                </a>
              ) : adStatus === 'loading' ? (
                <span className="stream-player__ad-spinner" aria-hidden />
              ) : (
                <p className="stream-player__ad-placeholder">
                  <span>{t('player.adUnavailable')}</span>
                  <small>{t('player.adSpace')}</small>
                </p>
              )}
            </div>
            <button
              type="button"
              className="stream-player__ad-skip"
              disabled={adLeft > 0}
              onClick={finishAdAndPlay}
            >
              {adLeft > 0 ? t('player.skipIn', { n: adLeft }) : t('player.skipAd')}
            </button>
          </div>
        </div>
      ) : null}

      {/* Loader: arranque o buffering durante reproducción */}
      {!showGate && !showAd && !showError && (loading || buffering || preparing || (!ready && streams?.length)) ? (
        <div className="stream-player__boot" role={loadingText ? 'status' : undefined} aria-hidden={!loadingText}>
          <span className="stream-player__spinner" aria-hidden="true" />
          {loadingText && <span className="stream-player__boot-text">{loadingText}</span>}
        </div>
      ) : null}

      {noticeOn && (notice || subsFailed) ? (
        <p className="stream-player__notice" role="status">{subsFailed ? t('player.searchSubsError') : notice}</p>
      ) : null}

      {/* Play / pausa grande al centro (después del gate / anuncio) */}
      {!locked && !panel && !showGate && !showAd && !showError && !loading && ready && !buffering && !preparing ? (
        <button
          type="button"
          className={`stream-player__center-btn${playing ? ' is-playing' : ''}`}
          aria-label={playing ? t('player.pause') : t('player.play')}
          onClick={e => {
            e.stopPropagation();
            toggle();
          }}
        >
          {playing ? (
            <svg width="28" height="28" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
              <rect x="6" y="5" width="4" height="14" rx="1" />
              <rect x="14" y="5" width="4" height="14" rx="1" />
            </svg>
          ) : (
            <svg width="32" height="32" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
              <path d="M8 5v14l11-7L8 5z" />
            </svg>
          )}
        </button>
      ) : null}

      {!locked && !showGate && !showAd && !showError ? (
        <div className="stream-player__ctl">
          <div
            className="stream-player__track"
            ref={barRef}
            style={{ '--sp-buffered-track': bufferTrack }}
            onPointerDown={onBarDown}
            onPointerMove={onBarMove}
            onPointerUp={onBarUp}
            onPointerCancel={() => {
              dragRef.current = false;
              const video = videoRef.current;
              setCurrent(video?.currentTime || 0);
              if (video) syncBufferTrack(video);
            }}
            role="slider"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(pct)}
            aria-label={t('player.playing')}
          >
            <span className="stream-player__played" style={{ width: `${pct}%` }} />
            <span className="stream-player__knob" style={{ left: `${pct}%` }} />
          </div>
          <div className="stream-player__row">
            <button type="button" className="stream-player__btn" aria-label={playing ? t('player.pause') : t('player.play')} onClick={toggle}>
              {playing ? <Pause size={18} fill="currentColor" strokeWidth={0} /> : <Play size={18} fill="currentColor" strokeWidth={0} />}
            </button>
            <button
              type="button"
              className="stream-player__btn stream-player__seek"
              aria-label={t('player.seekBack')}
              title={t('player.seekBack')}
              onClick={() => {
                seekBy(-5);
                showUi();
              }}
            >
              <RotateCcw size={18} />
              <span className="stream-player__seek-num">5</span>
            </button>
            <button
              type="button"
              className="stream-player__btn stream-player__seek"
              aria-label={t('player.seekForward')}
              title={t('player.seekForward')}
              onClick={() => {
                seekBy(5);
                showUi();
              }}
            >
              <RotateCw size={18} />
              <span className="stream-player__seek-num">5</span>
            </button>
            <span className="stream-player__time">
              {live ? t('player.live') : <>{fmt(current)}<span className="stream-player__time-duration"> / {fmt(duration)}</span></>}
            </span>
            <span className="stream-player__spacer" />

            <div className="stream-player__vol">
              <button
                type="button"
                className="stream-player__btn stream-player__mute"
                aria-label={muted ? t('player.unmute') : t('player.mute')}
                onClick={() => setMuted(value => !value)}
              >
                {volumeIcon}
              </button>
              {volumeSlider}
              <button
                type="button"
                ref={mobileVolumeRef}
                className="stream-player__btn stream-player__mobile-volume"
                aria-label={t('player.volume')}
                aria-expanded={panel === 'volume'}
                aria-controls={panel === 'volume' ? panelId : undefined}
                data-tv-back=""
                onClick={() => setPanel(panel === 'volume' ? null : 'volume')}
              >
                {volumeIcon}
              </button>
            </div>
            <button
              type="button"
              ref={settingsRef}
              className="stream-player__btn"
              aria-label={t('player.settings')}
              title={t('player.settings')}
              aria-expanded={settingsOpen}
              aria-controls={settingsOpen ? panelId : undefined}
              data-tv-back=""
              onClick={() => setPanel(settingsOpen ? null : 'settings')}
            >
              <Settings size={17} />
            </button>
            <button
              type="button"
              ref={lockRef}
              className="stream-player__btn"
              aria-label={t('player.lock')}
              title={t('player.lock')}
              onClick={toggleLock}
            >
              <LockOpen size={17} />
            </button>

            <button type="button" className="stream-player__btn" aria-label={full ? t('player.exitFullscreen') : t('player.fullscreen')} onClick={toggleFull}>
              {full ? <Minimize size={17} /> : <Maximize size={17} />}
            </button>
          </div>
        </div>
      ) : null}

      {/* Aparece y se va con los demás controles. Si la fuente falla, la nube queda para elegir otra. */}
      {!locked && !showGate && !showAd && !casting && (showCloud || (showCast && !showError)) ? (
        <div className="stream-player__top">
          {showCloud ? (
            <button
              type="button"
              ref={cloudRef}
              className="stream-player__btn"
              aria-label={[t('player.providers'), activeProviderLabel].filter(Boolean).join(': ')}
              title={t('player.switchProvider')}
              aria-expanded={panel === 'providers'}
              aria-controls={panel === 'providers' ? panelId : undefined}
              aria-busy={switchingProvider || undefined}
              data-tv-back=""
              disabled={!onSwitchProvider && !providers.length}
              onClick={() => setPanel(panel === 'providers' ? null : 'providers')}
            >
              <Cloud size={21} />
              {switchingProvider
                ? <RefreshCw strokeWidth={3} className="stream-player__cloud-mark spin" />
                : providers.length > 1 && activeProviderIndex >= 0
                  ? <span className="stream-player__cloud-mark" aria-hidden="true">{activeProviderIndex + 1}</span>
                  : null}
            </button>
          ) : null}
          {showCast && !showError ? (
            <button
              type="button"
              className={`stream-player__btn${cast.connected ? ' is-casting' : ''}`}
              aria-label={t('player.cast')}
              title={t('player.cast')}
              disabled={cast.connecting || castSending}
              onClick={onCastClick}
            >
              <Cast size={20} />
            </button>
          ) : null}
        </div>
      ) : null}

      {casting ? <CastPanel device={cast.device} media={casting} live={live} poster={poster} /> : null}

      {locked && (
        <button
          type="button"
          ref={unlockRef}
          className="stream-player__btn stream-player__unlock"
          aria-label={t('player.unlock')}
          title={t('player.unlock')}
          onClick={toggleLock}
        >
          <Lock size={20} />
        </button>
      )}

      {panel && !locked && !showGate && !showAd && (panel === 'providers' || !showError) && (
        <div
          id={panelId}
          ref={panelRef}
          className="stream-player__panel"
          data-panel={panel}
          role="group"
          aria-label={panelTitle}
          data-tv-trap=""
        >
          {panel === 'volume' ? (
            <div className="stream-player__panel-volume">
              <button
                type="button"
                className="stream-player__btn"
                aria-label={muted ? t('player.unmute') : t('player.mute')}
                onClick={() => setMuted(value => !value)}
              >{volumeIcon}</button>
              {volumeSlider}
            </div>
          ) : panel === 'settings' ? (
            settingsItems.map(({ id, label, icon: Icon, available }) => (
              <button
                type="button"
                key={id}
                className="stream-player__menu-item"
                data-panel-item={id}
                disabled={!available}
                onClick={() => setPanel(id)}
              >
                <Icon size={16} aria-hidden="true" />
                <span>{label}</span>
                {id === 'language' && AUDIO_TAGS[audioTag] ? <small>{AUDIO_TAGS[audioTag]}</small> : null}
                {id === 'language' && !audioTag && subsLang ? <small>{`VO + ${t('player.subtitles')}`}</small> : null}
                {id === 'resolution' ? <small>{qualityLabel}</small> : null}
                <ChevronRight size={14} aria-hidden="true" />
              </button>
            ))
          ) : (
            <>
              {panel === 'providers' ? (
                <p className="stream-player__panel-title">{panelTitle}</p>
              ) : (
                <button
                  type="button"
                  className="stream-player__menu-item stream-player__panel-back"
                  aria-label={t('player.backToSettings')}
                  data-tv-up=""
                  onClick={() => setPanel('settings')}
                >
                  <ChevronLeft size={16} aria-hidden="true" />
                  <span>{settingsTitle}</span>
                </button>
              )}
              {panel === 'language' && languageOptions.map(({ code, label }) => (
                <button
                  type="button" key={code}
                  className={`stream-player__menu-item${audioLang === code ? ' is-active' : ''}`}
                  aria-pressed={audioLang === code}
                  onClick={() => {
                    closePanel(true);
                    if (code !== audioLang) onAudioLangChange?.(code);
                  }}
                >
                  <span>{label}</span>
                  {audioLang === code ? <Check size={13} /> : null}
                </button>
              ))}
              {panel === 'providers' && (
                <>
                  {providers.map(entry => (
                    <button
                      type="button" key={entry.id}
                      className={`stream-player__menu-item${entry.id === activeProvider ? ' is-active' : ''}`}
                      aria-pressed={entry.id === activeProvider}
                      onClick={() => {
                        closePanel(true);
                        if (entry.id !== activeProvider && onSelectProvider) void switchProvider(() => onSelectProvider(entry.id));
                      }}
                    >
                      <Cloud size={15} aria-hidden="true" />
                      <span>{entry.label}</span>
                      {entry.id === activeProvider ? <Check size={14} /> : null}
                    </button>
                  ))}
                  {onSwitchProvider ? (
                    <button
                      type="button"
                      className="stream-player__menu-item is-accent"
                      aria-busy={switchingProvider}
                      onClick={() => { if (!switchingProvider) void switchProvider(); }}
                    >
                      <RefreshCw size={15} className={switchingProvider ? 'spin' : undefined} />
                      <span>{t(switchingProvider ? 'player.searchingSources' : 'player.findProvider')}</span>
                    </button>
                  ) : null}
                </>
              )}
              {panel === 'subtitles' && (
                <>
                  <button
                    type="button"
                    className={`stream-player__menu-item${!activeSub ? ' is-active' : ''}`}
                    aria-pressed={!activeSub}
                    onClick={disableSubs}
                  >
                    <span>{t('player.disable')}</span>
                    {!activeSub ? <Check size={13} /> : null}
                  </button>
                  {subLoading ? <p className="stream-player__menu-hint" role="status">{t('player.searchSubs')}</p> : null}
                  {subError ? <p className="stream-player__menu-hint" role="status">{subError}</p> : null}
                  {subList.map(sub => (
                    <button
                      type="button" key={`${sub.file_id}-${sub.language}`}
                      className={`stream-player__menu-item${activeSub?.file_id === sub.file_id ? ' is-active' : ''}`}
                      aria-pressed={activeSub?.file_id === sub.file_id}
                      aria-busy={subLoading}
                      onClick={() => { if (!subLoading) applySub(sub); }}
                    >
                      <span>{sub.label || sub.language}</span>
                      <small>
                        {sub.hearing_impaired ? 'SDH · ' : ''}
                        {sub.ai_translated || sub.machine_translated ? 'IA · ' : ''}
                        {(sub.downloads || 0) > 0 ? sub.downloads : ''}
                      </small>
                    </button>
                  ))}
                  {!subLoading && (subList.length > 0 || subError) ? (
                    <button type="button" className="stream-player__menu-item is-accent" onClick={loadSubList}>
                      {t('player.refresh')}
                    </button>
                  ) : null}
                </>
              )}
              {panel === 'resolution' && (
                <>
                  {qualityChoices.map(({ label, id, active, choose }) => (
                    <button
                      key={id} type="button"
                      className={`stream-player__menu-item${active ? ' is-active' : ''}`}
                      aria-pressed={active}
                      onClick={choose}
                    >
                      <span>{label}</span>
                      {active ? <Check size={13} /> : null}
                    </button>
                  ))}
                  {levels.length <= 1 && !byLink ? <p className="stream-player__menu-hint">{t('player.qualityUnavailable')}{onlyQuality ? ` (${onlyQuality})` : ''}</p> : null}
                </>
              )}
            </>
          )}
        </div>
      )}

      {flash && !locked ? (
        <div className="stream-player__flash stream-player__flash--vol" role={flash.message ? 'status' : undefined} aria-hidden={flash.message ? undefined : true}>
          {flash.volume === 0 ? <VolumeX size={20} /> : <Volume2 size={20} />}
          {flash.message ? <span>{flash.message}</span> : null}
        </div>
      ) : null}
    </div>
  );
}
