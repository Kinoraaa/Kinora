import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronLeft, ChevronRight, Download, Info, Loader2, Plus, Star , Users } from 'lucide-react';
import AnimatedList from './AnimatedList';
import AdPanel, { ResponsiveBanner } from './AdPanel';
import Comments from './Comments';
import PeekRating from './PeekRating';
import StreamPlayer from './StableStreamPlayer';
import EmbedPlayer from './EmbedPlayer';
import ShareMenu from './ShareMenu';
import RubberSegment from './RubberSegment';
import SagaQueue from './SagaQueue';
import { api, audioFilter, isPlaybackVerificationError, reportPlaybackStarted } from '../lib/media';
import { requestLogin } from '../lib/auth';
import { trackPlaybackBackup } from '../lib/playbackBackup';
import { createNextSource } from '../lib/nextSource';
import { getProgress, lastAudioLang, resumePoint } from '../lib/history';
import { AD_CREATIVES } from '../lib/ads';
import { normalizeAudioLang, labelForLang, AUDIO_LANGS, STREAM_LANG_CODES } from '../lib/audioLangs';
import { pathFor } from '../lib/routes';
import { isUpcoming } from '../lib/release';
import { useSagaQueue } from '../lib/sagaQueue';
import { tmdbSize } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import { itemKey } from '../lib/watchParty';
import { useI18n } from '../i18n';
import RoomPanel from './RoomPanel';
import './WatchView.css';

const EMPTY = [];
const STREAM_REQUEST_TIMEOUT = 55_000;
// Desde aquí un corte se toma por enlace caducado y no por fuente rota.
const LINK_AGE = 10 * 60_000;

function lookupMessage(t, failure, audioLang, isSeries, timedOut = false) {
  const code = failure?.error || failure?.message;
  const lang = labelForLang(audioLang, t);
  if (timedOut || code === 'provider_timeout') return t('player.sourceTimeout');
  if (code === 'media_turnstile_unavailable') return t('player.verificationUnavailable');
  if (code === 'media_turnstile_failed') return t('player.verificationFailed');
  if (isPlaybackVerificationError({ message: code })) return t('player.verificationRequired');
  if (code === 'parental') return t('player.parentalLookupBlocked');
  if (failure?.status === 429 || code === 'rate_limit') return t('player.lookupBusy');
  if (['media_session', 'media_challenge', 'media_visit', 'media_origin', 'media_browser'].includes(code)) {
    return t('player.lookupSessionError');
  }
  if (code === 'no_providers_for_lang') return t('player.noProviders', { lang });
  if (code === 'providers_unreachable' || failure?.error_class === 'ProviderDown' ||
      failure?.error_class === 'ProviderBlocked') return t('player.sourcesUnreachable');
  if (code === 'no_direct_source') return t('player.noDirectSource', { lang });
  if (['sources_unplayable', 'wrong_file', 'validation_failed', 'media_delivery_failed'].includes(code)) {
    return t('player.sourcesUnplayable');
  }
  if (code === 'no_stream' || code === 'no_stream_for_lang' || failure?.error_class === 'NoSource') {
    return t(isSeries ? 'player.langUnavailableSeries' : 'player.langUnavailable', { lang });
  }
  return t('player.lookupInterrupted');
}

/** Qué se oye cuando no hay doblaje en el idioma pedido. */
function languageNotice(t, data) {
  if (!data?.ok) return '';
  if (data.subs_lang) return t('player.noticeSubtitled', { lang: labelForLang(data.requested_lang, t) });
  if (data.sibling_es) return t('player.noticeOnlySpanish', { lang: labelForLang(data.lang, t) });
  return '';
}

/** Idioma de audio por defecto según ficha + preferencia del usuario. */
function defaultAudioLang(item, preferred, resumeLang) {
  if (item?.audio_filter !== 'dub' && STREAM_LANG_CODES.includes(resumeLang)) return resumeLang;
  return normalizeAudioLang(preferred);
}

export default function WatchView({
  item,
  detail,
  loading = false,
  error = '',
  related = [],
  relatedLoading = false,
  initialSeason = null,
  initialEpisode = null,
  saved = false,
  onToggleSaved,
  onOpenTitle,
  onSwapTitle,
  parental = false,
  preferredLang = 'es-MX',
  onRoom,
  room = null,
  onProgress = null,
  userId = null
}) {
  const { t, locale } = useI18n();
  const { lite } = useTvMode();
  const { queue: saga, setOrder: setSagaOrder } = useSagaQueue(item, { parental, locale });
  const isSeries = (item?.media ?? detail?.kind) === 'tv';
  const seasons = useMemo(
    () => (detail?.seasons ?? []).filter(entry => !isUpcoming(entry.air_date)),
    [detail?.seasons]
  );

  // Sin episodio pedido («Reproducir» o recargar la página) se abre por el que va la persona.
  const [start] = useState(() => (initialSeason === null && !room && isSeries && userId ? resumePoint(userId, item?.id) : null)
    ?? { season: initialSeason, episode: initialEpisode });
  const [season, setSeason] = useState(start.season);
  const [seasonData, setSeasonData] = useState(null);
  const [seasonRetry, setSeasonRetry] = useState(0);
  const [pickedEpisode, setEpisode] = useState(null);
  const activeSeasonData = seasonData?.number === season ? seasonData : null;
  const episodes = activeSeasonData?.episodes || EMPTY;
  const episode = activeSeasonData ? pickedEpisode : null;
  const waitingForSeason = isSeries && seasons.length > 0 && !seasons.some(entry => entry.number === season);
  const episodeLoading = isSeries && (
    loading || waitingForSeason || Boolean(detail?.id && season !== null && !activeSeasonData)
  );
  const episodeMessage = activeSeasonData?.error
    ? t('watch.episodesError')
    : t(activeSeasonData?.upcoming ? 'watch.episodeUpcoming' : 'watch.episodesEmpty');
  const [startedKey, setStartedKey] = useState('');
  const [dubKey, setDubKey] = useState('');
  const [streamData, setStreamData] = useState(null);
  const [retryLookup, setRetryLookup] = useState(0);
  // Los enlaces hallados al entrar caducan: si se pulsa «Reproducir» mucho después, se renuevan.
  const [freshLookup, setFreshLookup] = useState(0);
  const [streamLoading, setStreamLoading] = useState(false);
  const [streamError, setStreamError] = useState('');
  const [settledLookup, setSettledLookup] = useState(null);
  const [providerBusy, setProviderBusy] = useState(false);
  const providerRenewal = useRef(null);
  const [nextSource] = useState(createNextSource);
  // Cada proveedor que se encuentra queda guardado para poder volver al
  // anterior desde el panel del reproductor ("Proveedor 1, Proveedor 2…").
  const [downloadBusy, setDownloadBusy] = useState(false);
  const [downloadNote, setDownloadNote] = useState('');
  const downloadNoteTimer = useRef(0);
  const [providerSlots, setProviderSlots] = useState([]);
  const [activeSlot, setActiveSlot] = useState(null);
  const providerSeq = useRef(0);
  // Solo al abrir: lo que se va guardando mientras se ve no debe volver a buscar el video.
  const resumeLang = useMemo(
    () => (userId && item?.id ? lastAudioLang(userId, { id: item.id, media: isSeries ? 'tv' : 'movie' }) : undefined),
    [userId, item?.id, isSeries]
  );
  const startingAudioLang = room
    ? normalizeAudioLang(preferredLang)
    : defaultAudioLang(item, preferredLang, resumeLang);
  const [audioLang, setAudioLang] = useState(startingAudioLang);
  const [expanded, setExpanded] = useState(false);
  const [listVersion, setListVersion] = useState(0);
  const [seasonMenu, setSeasonMenu] = useState(false);

  const pendingEpisode = useRef(start.episode);
  const listClick = useRef(false);
  const pickerRef = useRef(null);
  const playerRef = useRef(null);
  const streamToken = useRef(0);
  const streamRequest = useRef(null);
  const playbackRace = useRef(null);
  const playbackTrace = useRef(null);
  const getPlaybackTrace = useCallback(() => {
    if (playbackTrace.current === null) {
      const bytes = window.crypto?.getRandomValues(new Uint8Array(8));
      playbackTrace.current = bytes ? Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('') : '';
    }
    return playbackTrace.current;
  }, []);
  const itemAudio = audioFilter(item);

  // Cada episodio tiene su minuto: el del que se abrió no vale para los siguientes.
  const resumeTime = !isSeries || episode ? getProgress(userId, {
    id: detail?.id ?? item?.id,
    media: isSeries ? 'tv' : 'movie',
    season,
    episode: episode?.number,
  })?.currentTime || 0 : 0;

  // Con la ficha cargada: temporada pedida o la primera.
  useEffect(() => {
    if (!isSeries || !seasons.length) return;
    setSeason(current => {
      if (current !== null && seasons.some(entry => entry.number === current)) return current;
      const wanted = seasons.some(entry => entry.number === start.season) ? start.season : seasons[0].number;
      return wanted;
    });
  }, [isSeries, seasons, start]);

  // Si el episodio cambia desde "anterior/siguiente", la lista se remonta para
  // que el resaltado coincida con el episodio que se esta reproduciendo.
  useEffect(() => {
    if (!episode) return;
    if (listClick.current) {
      listClick.current = false;
      return;
    }
    setListVersion(value => value + 1);
  }, [episode]);

  // Episodios de la temporada activa.
  useEffect(() => {
    if (!isSeries || season === null || !detail?.id) return undefined;
    const controller = new AbortController();
    let active = true;
    const deadline = setTimeout(() => controller.abort(), 15_000);
    setSeasonData(null);
    setEpisode(null);
    const params = {
      id: detail.id,
      season,
      audio: itemAudio
    };
    api('/api/season', params, controller.signal)
      .then(data => {
        if (!active) return;
        const catalogue = Array.isArray(data?.episodes) ? data.episodes : [];
        const list = catalogue.filter(entry => !isUpcoming(entry.air_date));
        const wanted = pendingEpisode.current;
        pendingEpisode.current = null;
        const upcoming = catalogue.some(entry => entry.number === wanted && isUpcoming(entry.air_date));
        setSeasonData({ number: season, episodes: list, upcoming });
        setEpisode(upcoming ? null : list.find(entry => entry.number === wanted) ?? list[0] ?? null);
      })
      .catch(() => {
        if (active) setSeasonData({ number: season, error: true });
      })
      .finally(() => clearTimeout(deadline));
    return () => {
      active = false;
      clearTimeout(deadline);
      controller.abort();
    };
  }, [isSeries, season, detail?.id, itemAudio, seasonRetry]);

  // Temporada que se explora en la lista sin tocar la que se reproduce.
  // null = la lista sigue al episodio en curso.
  const [browseSeason, setBrowseSeason] = useState(null);
  const [browseData, setBrowseData] = useState(null);
  const browsing = browseSeason !== null && browseSeason !== season;
  const listSeason = browsing ? browseSeason : season;
  const browseReady = browsing && browseData?.number === browseSeason ? browseData : null;
  const listEpisodes = browsing ? browseReady?.episodes || EMPTY : episodes;
  const listLoading = browsing ? !browseReady : episodeLoading;
  const listMessage = browsing
    ? t(browseReady?.error ? 'watch.episodesError' : 'watch.episodesEmpty')
    : episodeMessage;

  // Al cambiar el episodio que suena (anterior/siguiente, otra temporada) la lista vuelve a él.
  useEffect(() => {
    setBrowseSeason(null);
  }, [season]);

  useEffect(() => {
    if (!browsing || !detail?.id) return undefined;
    const controller = new AbortController();
    let active = true;
    const deadline = setTimeout(() => controller.abort(), 15_000);
    api('/api/season', { id: detail.id, season: browseSeason, audio: itemAudio }, controller.signal)
      .then(data => {
        if (!active) return;
        const catalogue = Array.isArray(data?.episodes) ? data.episodes : [];
        setBrowseData({ number: browseSeason, episodes: catalogue.filter(entry => !isUpcoming(entry.air_date)) });
      })
      .catch(() => {
        if (active) setBrowseData({ number: browseSeason, episodes: EMPTY, error: true });
      })
      .finally(() => clearTimeout(deadline));
    return () => {
      active = false;
      clearTimeout(deadline);
      controller.abort();
    };
  }, [browsing, browseSeason, detail?.id, itemAudio]);

  const pickSeason = number => {
    // La opción elegida desaparece al cerrar el menú: sin esto el foco caía en
    // <body> y el control remoto perdía la posición.
    if (pickerRef.current?.contains(document.activeElement)) {
      pickerRef.current.querySelector('.watch__pick')?.focus({ preventScroll: true });
    }
    setSeasonMenu(false);
    setBrowseSeason(number === season ? null : number);
  };

  const pickListEpisode = index => {
    const entry = listEpisodes[index];
    if (!entry) return;
    if (!browsing) {
      listClick.current = true;
      setEpisode(entry);
      return;
    }
    // Elegir un episodio de otra temporada sí cambia lo que se reproduce.
    pendingEpisode.current = entry.number;
    setSeason(browseSeason);
  };

  // Quien lleva la sala cambió de capítulo: esta pantalla se va con él.
  const followRoomEpisode = next => {
    setBrowseSeason(null);
    if (next.season === season && activeSeasonData) {
      const entry = episodes.find(row => row.number === next.episode);
      if (entry) setEpisode(entry);
      return;
    }
    if (!seasons.some(entry => entry.number === next.season)) return;
    pendingEpisode.current = next.episode;
    setSeason(next.season);
  };

  useEffect(() => {
    setAudioLang(startingAudioLang);
  }, [startingAudioLang]);

  // Resolución de stream real (HLS/MP4) vía backend híbrido.
  const streamId = detail?.id ?? item?.id;
  const imdbId = detail?.imdb_id || item?.imdb_id;
  const episodeNumber = episode?.number;
  const canResolve = Boolean(streamId && (!isSeries || (!episodeLoading && episodeNumber && season !== null)));
  const lookupKey = JSON.stringify([streamId, imdbId, isSeries, season, episodeNumber, audioLang, retryLookup, freshLookup]);
  const waitingForStream = canResolve && settledLookup !== lookupKey;
  // La búsqueda empieza al entrar; «Reproducir» solo pone a andar lo encontrado.
  const playKey = `${streamId}:${season}:${episodeNumber}`;
  const playbackRequested = startedKey === playKey;
  const lookupFailed = canResolve && !waitingForStream && !streamLoading && !streamData?.ok && !streamData?.embeds?.length;
  useEffect(() => {
    const token = ++streamToken.current;
    streamRequest.current?.abort();
    playbackRace.current = null;
    if (!streamId) return undefined;

    // Series: esperar a tener episodio elegido.
    if (!canResolve) {
      setStreamData(null);
      setStreamError('');
      setStreamLoading(false);
      return undefined;
    }

    const controller = new AbortController();
    streamRequest.current = controller;
    setStreamLoading(true);
    setSettledLookup(null);
    setStreamError('');
    setStreamData(null);
    setProviderSlots(EMPTY);
    setActiveSlot(null);

    const params = {
      id: streamId,
      media: isSeries ? 'tv' : 'movie',
      lang: audioLang,
      trace: getPlaybackTrace(),
      imdb: imdbId,
      report_missing: '1',
      auto: '1',
      nocache: retryLookup ? '1' : undefined,
    };
    if (isSeries) {
      params.season = season;
      params.episode = episodeNumber;
    }

    // Pequeña espera antes de pedir el stream: al abrir un título el idioma de
    // audio, la ficha y el IMDb llegan en cuestión de milisegundos y cada cambio
    // lanzaba otra resolución completa en el servidor (hasta 4 cadenas de
    // proveedores a la vez para el mismo título).
    let deadline;
    const race = { managed: false, primary: null, backup: null, pending: null, usedBackup: false };
    const backupController = new AbortController();
    race.backupLink = trackPlaybackBackup({
      signal: backupController.signal,
      container: playerRef.current,
      onUpdate: data => {
        race.backup = data;
        setProviderSlots(slots => slots.map(slot => (slot.id === 2 ? { id: 2, data, at: Date.now() } : slot)));
      },
    });
    playbackRace.current = race;
    const timer = setTimeout(() => {
      const startDeadline = () => {
        clearTimeout(deadline);
        deadline = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
      };
      startDeadline();
      race.pending = api('/api/stream', params, controller.signal, {
        discreet: true,
        onRequest: startDeadline,
        onVerification: () => clearTimeout(deadline),
        onCandidate: (event, data) => {
          if (token !== streamToken.current || controller.signal.aborted) return;
          race.managed = true;
          if (event === 'started' || event === 'waiting') {
            startDeadline();
            return;
          }
          if (event === 'backup') {
            providerSeq.current = 2;
            setProviderSlots(slots => [...slots, { id: 2, data, at: Date.now() }]);
            race.backupLink.set(data);
          } else {
            race.primary = data;
            providerSeq.current = 1;
            setProviderSlots([{ id: 1, data, at: Date.now() }]);
            setActiveSlot(1);
            setStreamData(data);
            setSettledLookup(lookupKey);
            setStreamLoading(false);
          }
        },
      })
        .then(data => {
          if (token !== streamToken.current || race.primary) return;
          setStreamData(data);
          if (data?.ok) {
            providerSeq.current = 1;
            setProviderSlots([{ id: 1, data, at: Date.now() }]);
            setActiveSlot(1);
          }
          if (!data?.ok) {
            setStreamError(lookupMessage(t, data, audioLang, isSeries));
          } else {
            setStreamError('');
          }
        })
        .catch(error => {
          if (token !== streamToken.current || race.primary) return;
          setStreamError(lookupMessage(t, error, audioLang, isSeries, controller.signal.aborted));
          setStreamData(null);
        })
        .finally(() => {
          clearTimeout(deadline);
          race.settled = true;
          if (token === streamToken.current) {
            setSettledLookup(lookupKey);
            setStreamLoading(false);
          }
        });
    }, 200);

    return () => {
      streamToken.current += 1;
      clearTimeout(timer);
      clearTimeout(deadline);
      streamRequest.current?.abort();
      backupController.abort();
      nextSource.drop();
      providerRenewal.current?.abort();
    };
  }, [streamId, imdbId, isSeries, season, episodeNumber, audioLang, lookupKey, retryLookup, t, getPlaybackTrace, canResolve, nextSource]);

  const beginPlayback = () => {
    setStartedKey(playKey);
    reportPlaybackStarted();
    const found = providerSlots.find(entry => entry.id === activeSlot);
    const ttl = (Number(found?.data?.playback_ttl) || 300) * 1000;
    if (found && Date.now() - found.at > ttl - 10_000) setFreshLookup(value => value + 1);
  };

  const useBackup = async (manual = false) => {
    const race = playbackRace.current;
    if (!race?.managed || (!manual && race.usedBackup)) return false;
    if (!race.backup) await race.pending;
    if (race !== playbackRace.current || !race.backup || (!manual && race.usedBackup)) return false;
    const backup = await race.backupLink.take();
    if (!backup || race !== playbackRace.current || (!manual && race.usedBackup)) return false;
    race.usedBackup = true;
    setActiveSlot(2);
    setStreamError('');
    setStreamData(backup);
    return true;
  };

  /** Enlaces nuevos del mismo proveedor, sin buscar otra vez en todos. null si ya no los da. */
  const renewSource = async data => {
    if (!data?.alt_token || providerRenewal.current) return null;
    const token = streamToken.current;
    const controller = new AbortController();
    providerRenewal.current = controller;
    let timer;
    const startDeadline = () => {
      clearTimeout(timer);
      timer = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
    };
    startDeadline();
    try {
      const result = await api('/api/stream', {
        id: streamId,
        media: isSeries ? 'tv' : 'movie',
        lang: audioLang,
        trace: getPlaybackTrace(),
        imdb: imdbId,
        season: isSeries ? season : undefined,
        episode: isSeries ? episodeNumber : undefined,
        renew: data.alt_token,
      }, controller.signal, {
        onRequest: startDeadline,
        onVerification: () => clearTimeout(timer),
      });
      if (controller.signal.aborted || token !== streamToken.current || !result?.ok || !result.streams?.length) return null;
      return { ...data, ...result };
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
      if (providerRenewal.current === controller) providerRenewal.current = null;
    }
  };

  // El mismo proveedor con enlace nuevo, sin avisar a `streamData`: cambiarlo reiniciaría el video.
  const renewLink = async () => {
    const slot = providerSlots.find(entry => entry.id === activeSlot);
    const renewed = slot ? await renewSource(slot.data) : null;
    if (!renewed) return null;
    setProviderSlots(slots => slots.map(entry => (entry.id === slot.id ? { ...entry, data: renewed, at: Date.now() } : entry)));
    return renewed.streams;
  };

  const retrySource = async ({ reason } = {}) => {
    if (isSeries && !episodeNumber) {
      if (activeSeasonData?.error) setSeasonRetry(value => value + 1);
      return false;
    }
    if (!streamId || streamLoading || waitingForStream) return false;
    const recoveringPlayback = reason === 'startup_exhaust' || reason === 'mid_play_exhaust';
    if (!recoveringPlayback) {
      setRetryLookup(value => value + 1);
      return true;
    }
    // Tras una pausa larga lo que caduca es el enlace, no la fuente: se renueva y se sigue
    // donde iba, sin volver a la pantalla de búsqueda.
    const slot = providerSlots.find(entry => entry.id === activeSlot);
    if (reason === 'mid_play_exhaust' && slot && Date.now() - slot.at > LINK_AGE) {
      const token = streamToken.current;
      const renewed = await renewSource(slot.data);
      if (token !== streamToken.current) return false;
      if (renewed) {
        setProviderSlots(slots => slots.map(entry => (entry.id === slot.id ? { ...entry, data: renewed, at: Date.now() } : entry)));
        setStreamData(renewed);
        return true;
      }
    }
    const race = playbackRace.current;
    if (race?.managed) {
      if (activeSlot !== 2 && await useBackup()) return true;
      if (activeSlot === 2 && !race.recoveredBackup && streamData?.renewal) {
        race.recoveredBackup = true;
        const renewed = await race.backupLink.recover();
        if (renewed && race === playbackRace.current) {
          setStreamData(renewed);
          return true;
        }
      }
      if (race !== playbackRace.current) return false;
    }
    playbackRace.current = null;
    const token = ++streamToken.current;
    streamRequest.current?.abort();
    const controller = new AbortController();
    streamRequest.current = controller;
    let deadline;
    const startDeadline = () => {
      clearTimeout(deadline);
      deadline = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
    };
    startDeadline();
    setStreamLoading(true);
    setStreamError('');
    try {
      const data = await api('/api/stream', {
        id: streamId,
        media: isSeries ? 'tv' : 'movie',
        lang: audioLang,
        trace: getPlaybackTrace(),
        imdb: imdbId,
        season: isSeries ? season : undefined,
        episode: isSeries ? episodeNumber : undefined,
        // Las fuentes ya agotadas se excluyen también cuando falló el proxy.
        alt: streamData?.alt_token || undefined,
        report_missing: !streamData?.ok ? '1' : undefined,
        // Con la app de escritorio: lo que falló en este equipo lo busca la VM.
        playback_failed: '1',
        nocache: '1'
      }, controller.signal, {
        onRequest: startDeadline,
        onVerification: () => clearTimeout(deadline),
      });
      if (token !== streamToken.current) return false;
      setStreamData(data);
      if (data?.ok) {
        const slotId = ++providerSeq.current;
        setProviderSlots(slots => [...slots, { id: slotId, data, at: Date.now() }]);
        setActiveSlot(slotId);
      } else {
        setStreamError(lookupMessage(t, data, audioLang, isSeries));
      }
      return Boolean(data?.ok);
    } catch (error) {
      if (token === streamToken.current) {
        setStreamData(null);
        setStreamError(lookupMessage(t, error, audioLang, isSeries, controller.signal.aborted));
      }
      return false;
    } finally {
      clearTimeout(deadline);
      if (token === streamToken.current) setStreamLoading(false);
    }
  };

  // "Cambiar de proveedor": mismo título y mismo idioma, otro servidor.
  // El token `alt` viaja firmado desde el backend y acumula los proveedores ya
  // usados. Si no hay reemplazo se devuelve false y el reproductor sigue igual.
  const lastToken = providerSlots[providerSlots.length - 1]?.data.alt_token || streamData?.alt_token;
  const findNext = signal => api('/api/stream', {
    id: streamId,
    media: isSeries ? 'tv' : 'movie',
    lang: audioLang,
    trace: getPlaybackTrace(),
    imdb: imdbId,
    season: isSeries ? season : undefined,
    episode: isSeries ? episodeNumber : undefined,
    alt: lastToken,
    auto: '1',
  }, signal);
  const prepareSwitch = () => {
    const race = playbackRace.current;
    // La carrera del principio sigue buscando, o ya dejó un proveedor listo.
    if (!canResolve || providerBusy || (race?.managed && !race.usedBackup && (race.backup || !race.settled))) return;
    nextSource.prepare(lastToken, findNext);
  };
  const switchProvider = async () => {
    if (providerBusy || providerRenewal.current) return false;
    const race = playbackRace.current;
    if (race?.managed && !race.usedBackup && await useBackup()) return true;
    if (!canResolve || race !== playbackRace.current) return false;
    const token = streamToken.current;
    setProviderBusy(true);
    try {
      const data = await nextSource.take(lastToken, findNext);
      if (token !== streamToken.current) return false;
      const next = data?.ok ? data.streams || [] : [];
      const current = streamData?.streams || [];
      const keyOf = list => list.map(s => s.proxy_url || s.url || '').join(';;');
      if (!next.length || keyOf(next) === keyOf(current)) return false;
      const slotId = providerSeq.current + 1;
      providerSeq.current = slotId;
      setProviderSlots(list => [...list, { id: slotId, data, at: Date.now() }]);
      setActiveSlot(slotId);
      setStreamError('');
      setStreamData(data);
      // Ya manda lo elegido a mano, no la carrera del principio.
      playbackRace.current = null;
      return true;
    } catch (err) {
      console.warn('[watch] cambiar proveedor falló', err);
      return false;
    } finally {
      setProviderBusy(false);
    }
  };

  // Volver a un proveedor ya cargado (el nuevo no convencía o falló).
  const selectProvider = async slotId => {
    const slot = providerSlots.find(entry => entry.id === slotId);
    if (!slot || providerBusy || providerRenewal.current) return false;
    const race = playbackRace.current;
    const isBackup = race?.managed && slotId === 2;
    const ttl = (Number(slot.data?.playback_ttl) || 60) * 1000;
    const stale = Date.now() - slot.at > Math.max(15_000, ttl - 10_000);
    if (isBackup && (!stale || slot.data?.renewal) && await useBackup(true)) return true;
    if (race !== playbackRace.current || providerRenewal.current) return false;

    let data = slot.data;
    if (stale || isBackup) {
      data = await renewSource(data);
      if (!data) return false;
      setProviderSlots(slots => slots.map(entry => entry.id === slotId ? { id: slotId, data, at: Date.now() } : entry));
      if (isBackup) {
        race.usedBackup = true;
        race.backup = data;
        race.backupLink.set(data);
      }
    }
    setStreamError('');
    setActiveSlot(slotId);
    setStreamData(data);
    return true;
  };

  // Prefetch del episodio siguiente (mientras se ve el actual → play casi al instante)
  useEffect(() => {
    if (!playbackRequested || !streamData?.ok || !isSeries || !episode || season == null) return undefined;
    const id = detail?.id ?? item?.id;
    if (!id) return undefined;
    const idx = episodes.findIndex(entry => entry.number === episode.number);
    if (idx < 0 || idx >= episodes.length - 1) return undefined;
    const next = episodes[idx + 1];
    if (!next?.number) return undefined;
    const params = {
      id,
      media: 'tv',
      lang: audioLang,
      trace: getPlaybackTrace(),
      season,
      episode: next.number,
      imdb: detail?.imdb_id || item?.imdb_id || undefined
    };
    api('/api/prefetch', params).catch(() => {});
    return undefined;
  }, [playbackRequested, streamData?.ok, isSeries, episode, season, episodes, audioLang, detail?.id, item?.id, detail?.imdb_id, item?.imdb_id, getPlaybackTrace]);


  // Con muchas temporadas el menu se cierra al tocar fuera.
  useEffect(() => {
    if (!seasonMenu) return undefined;
    const onDown = event => {
      if (!pickerRef.current?.contains(event.target)) setSeasonMenu(false);
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [seasonMenu]);

  useEffect(() => {
    setSeasonMenu(false);
  }, [season]);

  // Escape cierra el menu de temporadas (el reproductor gestiona el suyo).
  useEffect(() => {
    const onKey = event => {
      if (event.key !== 'Escape' || document.fullscreenElement) return;
      if (seasonMenu) setSeasonMenu(false);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [seasonMenu]);

  const poster = isSeries ? episode?.still || detail?.backdrop || item?.backdrop : detail?.backdrop || item?.backdrop;

  const rating = Number(detail?.rating ?? item?.rating ?? 0);
  const genres = detail?.genres ?? [];
  const audios = detail?.audio ?? item?.audio ?? [];
  const overview = isSeries && episode ? episode.overview || detail?.overview : detail?.overview || item?.overview || '';
  const long = overview.length > 300;
  const about = expanded || !long ? overview : `${overview.slice(0, 300).trimEnd()}…`;

  const year = detail?.year || item?.year;
  const currentSeason = seasons.find(entry => entry.number === listSeason) ?? null;
  // Cuántas temporadas hay ya lo dice la lista de episodios.
  const runtime = episode?.runtime || detail?.runtime;
  // Sin nombre propio, TMDB repite «Episodio 4»: el número ya va delante.
  const episodeName = /^(episod[ei]o?|épisode|episódio|folge)\s+\d+$/i.test(episode?.name || '')
    || episode?.name === t('watch.seasonEpisode', { s: season, e: episode?.number }).split(' · ')[1] ? '' : episode?.name;

  // Un título sin estrenar no tiene qué reproducir: se abre su ficha.
  const pickSagaTitle = entry => (isUpcoming(entry.release) ? onOpenTitle : onSwapTitle)?.(entry);
  const sagaBefore = saga?.entries[saga.index - 1];
  const sagaAfter = saga?.entries[saga.index + 1];

  const episodeIndex = episodes.findIndex(entry => entry.number === episode?.number);
  const jump = delta => {
    const next = episodes[episodeIndex + delta];
    if (!next) return;
    setEpisode(next);
    if (window.innerWidth < 980) {
      playerRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  // El que toca después, para «Seguir viendo»: null si ya no hay más.
  const nextSeason = season > 0 && episodeIndex === episodes.length - 1 ? seasons.find(entry => entry.number > season) : null;
  const following = episodes[episodeIndex + 1]
    ? { season, episode: episodes[episodeIndex + 1].number, name: episodes[episodeIndex + 1].name || '' }
    : nextSeason ? { season: nextSeason.number, episode: 1, name: '' } : null;

  const listItems = listEpisodes.map(entry => ({
    id: entry.number,
    image: entry.still || detail?.poster || item?.poster || null,
    title: `E${entry.number} · ${entry.name}`,
    description: entry.overview || undefined,
    meta: entry.runtime ? `${entry.runtime} min` : entry.air_date || undefined
  }));

  // ── Compartir + descargar ───────────────────────────────────────
  const shareTitle = detail?.title || item?.title || '';
  const shareUrl = item ? `${window.location.origin}${pathFor({ name: 'title', item }, t)}` : '';
  const playerStreams = streamData?.ok ? streamData.streams || [] : [];
  const canDownload = playerStreams.some(entry => entry?.proxy_url || (entry?.direct && entry?.url));
  const downloadName = [
    shareTitle || 'Kinora',
    detail?.year || item?.year ? `(${detail?.year || item?.year})` : '',
    isSeries && episode
      ? `S${String(season ?? 1).padStart(2, '0')}E${String(episode.number ?? 1).padStart(2, '0')}`
      : ''
  ]
    .filter(Boolean)
    .join(' ');

  const flashDownloadNote = message => {
    setDownloadNote(message);
    window.clearTimeout(downloadNoteTimer.current);
    downloadNoteTimer.current = window.setTimeout(() => setDownloadNote(''), 6000);
  };

  /**
   * Descarga el stream que se está reproduciendo: el backend recompone el HLS
   * en un único archivo, así que el botón sirve para cualquier proveedor.
   * La consulta contiene el permiso de reproducción emitido por /api/stream.
   */
  const downloadContent = async () => {
    if (!userId) {
      requestLogin('download', startDownload);
      return;
    }
    startDownload();
  };

  const startDownload = async () => {
    const target = playerStreams.find(entry => entry?.proxy_url || (entry?.direct && entry?.url));
    const downloadUrl = entry => {
      // El enlace del motor local no vale en el servidor: se pide otro al descargar.
      const qs = entry?.proxy_url?.startsWith('/') ? entry.proxy_url.split('?')[1] : '';
      return qs ? `/api/download?${qs}&name=${encodeURIComponent(downloadName)}` : '';
    };
    let base = downloadUrl(target);
    if (!target) {
      flashDownloadNote(t('watch.downloadUnavailable'));
      return;
    }
    const check = url => fetch(`${url}&check=1`, { headers: { Accept: 'application/json' } });
    setDownloadBusy(true);
    setDownloadNote('');
    try {
      let probe = base ? await check(base) : null;
      if ((target.direct || !base) && (!probe || probe.status === 403)) {
        // Request a protected grant only when the user chooses to download.
        const renewed = await api('/api/stream', {
          id: streamId,
          media: isSeries ? 'tv' : 'movie',
          lang: audioLang,
          imdb: imdbId,
          season: isSeries ? season : undefined,
          episode: isSeries ? episodeNumber : undefined,
          force_proxy: '1'
        });
        base = downloadUrl(renewed?.streams?.find(entry => entry?.proxy_url));
        if (!base) throw new Error('unavailable');
        probe = await check(base);
      }
      const info = await probe.json().catch(() => null);
      if (!probe.ok || !info?.ok) throw new Error(info?.error || 'unavailable');
      const anchor = document.createElement('a');
      anchor.href = base;
      anchor.download = '';
      anchor.rel = 'noopener';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      flashDownloadNote(t('watch.downloading'));
    } catch {
      flashDownloadNote(t('watch.downloadUnavailable'));
    } finally {
      setDownloadBusy(false);
    }
  };

  // Último recurso: ningún proveedor dio stream directo, pero hay reproductor embebible.
  const embedFallback = playbackRequested && !waitingForStream && !streamLoading && (!isSeries || episode)
    && streamData?.embeds?.length && (!streamData.ok || dubKey === lookupKey) ? streamData.embeds : null;
  // Suena otro audio, pero hay un reproductor externo con el pedido: se ofrece, no se impone.
  const dubOffer = playbackRequested && !waitingForStream && !streamLoading
    && streamData?.ok && streamData.embeds?.length > 0;

  return (
    <main className="watch view">
      <div className="shell watch__inner">
        <div className="watch__grid">
          <div className="watch__player playback-dock" ref={playerRef}>
            {embedFallback ? (
              <EmbedPlayer
                embeds={embedFallback}
                title={detail?.title || item?.title}
                audioLang={audioLang}
                availableLangs={AUDIO_LANGS}
                onAudioLangChange={code => setAudioLang(normalizeAudioLang(code))}
              />
            ) : (
            <StreamPlayer
              streams={!waitingForStream && (!isSeries || episode) && streamData?.ok ? streamData.streams || EMPTY : EMPTY}
              poster={poster}
              title={[detail?.title || item?.title, isSeries && episode ? `${season}x${String(episode.number).padStart(2, '0')}` : '']
                .filter(Boolean).join(' · ')}
              autoPlay={false}
              loading={loading || streamLoading || episodeLoading || waitingForStream}
              loadingText={playbackRequested && (streamLoading || waitingForStream) ? t('player.searchingSources') : ''}
              onRequestStreams={!playbackRequested && !lookupFailed && (canResolve || loading || episodeLoading)
                ? beginPlayback
                : null}
              emptyText={isSeries && !episode ? episodeMessage : streamError || t('player.lookupInterrupted')}
              tmdbId={detail?.id ?? item?.id}
              imdbId={detail?.imdb_id || item?.imdb_id || null}
              mediaType={isSeries ? 'tv' : 'movie'}
              season={isSeries ? season : null}
              episode={isSeries && episode ? episode.number : null}
              audioLang={audioLang}
              onSwitchProvider={streamData?.ok ? switchProvider : null}
              onPrepareSwitch={streamData?.ok ? prepareSwitch : null}
              onRenewLink={streamData?.ok ? renewLink : null}
              providers={providerSlots.map((slot, index) => ({
                id: slot.id,
                label: t('player.providerN', { n: index + 1 })
              }))}
              activeProvider={activeSlot}
              onSelectProvider={selectProvider}
              availableLangs={AUDIO_LANGS}
              onAudioLangChange={code => {
                setAudioLang(normalizeAudioLang(code));
              }}
              subsLang={(streamData?.ok && streamData.subs_lang) || ''}
              externalSubs={Boolean(streamData?.ok && streamData.external_subs)}
              notice={languageNotice(t, streamData)}
              initialTime={resumeTime}
              onProgress={
                onProgress
                  ? (currentTime, duration) =>
                      onProgress(currentTime, duration, {
                        season: isSeries ? season : null,
                        episode: isSeries ? episode?.number : null,
                        episodeName: isSeries ? episode?.name : '',
                        next: isSeries && episode ? following : undefined,
                        title: detail?.title || item?.title,
                        poster: detail?.poster || item?.poster,
                        backdrop: detail?.backdrop || item?.backdrop,
                        year: detail?.year || item?.year,
                        kind: item?.kind || (isSeries ? 'tv' : 'movie'),
                        media: isSeries ? 'tv' : 'movie',
                        id: detail?.id || item?.id,
                        audioLang: streamData?.ok ? streamData.requested_lang : undefined,
                      })
                  : null
              }
              onReResolve={!isSeries || episode || activeSeasonData?.error ? retrySource : null}
            />
            )}
            {dubOffer && (
              <button
                type="button"
                className="embed-player__switch"
                onClick={() => setDubKey(value => (value === lookupKey ? '' : lookupKey))}
              >
                {t(embedFallback ? 'player.embedBack' : 'player.embedDub', { lang: labelForLang(streamData.requested_lang || audioLang, t) })}
              </button>
            )}
          </div>

          <section className="watch__main">
            <header className="watch__head">
              <div className="watch__headtext">
                <h1 className="watch__title">{detail?.title || item?.title}</h1>
                {isSeries && episode ? (
                  <p className="watch__epname">
                    <abbr
                      className="watch__epnum"
                      title={t('watch.seasonEpisode', { s: season, e: episode.number })}
                    >
                      {`T${season} · E${episode.number}`}
                    </abbr>
                    {episodeName}
                  </p>
                ) : null}

                <div className="watch__meta">
                  {rating > 0 ? (
                    <span className="watch__score">
                      <PeekRating
                        value={rating / 2}
                        count={5}
                        shape="star"
                        readOnly
                        size={15}
                        riseDuration={0}
                        activeColor="#f5b400"
                        idleColor="rgba(234, 242, 255, 0.22)"
                      />
                      <strong>{rating.toFixed(1)}</strong>
                    </span>
                  ) : (
                    <span className="watch__score">
                      <Star size={13} fill="currentColor" strokeWidth={0} />
                      {t('watch.noRating')}
                    </span>
                  )}
                  {isSeries && episode?.air_date ? <span>{episode.air_date}</span> : year ? <span>{year}</span> : null}
                  {runtime ? <span>{runtime} min</span> : null}
                </div>
              </div>

              <div className="watch__actions">
                <button
                  type="button"
                  className={`watch__action watch__action--download${downloadNote ? ' has-note' : ''}`}
                  aria-label={t('watch.download')}
                  title={downloadNote || t('watch.download')}
                  onClick={downloadContent}
                  disabled={downloadBusy || !canDownload}
                >
                  {downloadBusy ? <Loader2 size={16} className="spin" /> : <Download size={16} />}
                  <span className="watch__action-label">
                    {downloadBusy ? t('watch.preparing') : downloadNote || t('watch.download')}
                  </span>
                </button>
                <button
                  type="button"
                  className="watch__action"
                  onClick={() => onRoom?.(item, { season, episode: episode?.number || episode })}
                  disabled={!onRoom}
                  title={t('room.withFriends') || 'Ver con amigos'}
                >
                  <Users size={16} />
                  <span className="watch__action-label">{t('room.withFriends') || 'Ver con amigos'}</span>
                </button>
                <button
                  type="button"
                  className={`watch__action${saved ? ' is-on' : ''}`}
                  onClick={() => onToggleSaved?.(item)}
                  aria-pressed={saved}
                  title={saved ? t('watch.inList') : t('watch.myList')}
                >
                  {saved ? <Check size={16} /> : <Plus size={16} />}
                  <span className="watch__action-label">{saved ? t('watch.inList') : t('watch.myList')}</span>
                </button>
                <button type="button" className="watch__action" title={t('watch.details')} onClick={() => onOpenTitle?.(item)}>
                  <Info size={16} />
                  <span className="watch__action-label">{t('watch.details')}</span>
                </button>
                <ShareMenu variant="icon" url={shareUrl} title={shareTitle} />
              </div>
            </header>

            {error ? (
              <div className="watch__notice" role="alert">
                {error}
              </div>
            ) : null}

            {audios.length || genres.length ? (
              <div className="watch__tags">
                {audios.map(audio => (
                  <span key={audio} className="tag tag--audio">
                    {t(`audio.${audio}`)}
                  </span>
                ))}
                {genres.slice(0, 5).map(genre => (
                  <span key={genre} className="tag">
                    {genre}
                  </span>
                ))}
              </div>
            ) : null}

            <p className="watch__desc" data-expanded={expanded ? '' : undefined}>
              {about || t('watch.emptyOverview')}
            </p>
            {long ? (
              <button type="button" className="watch__more" onClick={() => setExpanded(value => !value)}>
                {expanded ? t('common.less') : t('common.more')}
              </button>
            ) : null}

            {isSeries && episode ? (
              <div className="watch__naveps">
                <button type="button" onClick={() => jump(-1)} disabled={episodeIndex <= 0}>
                  <ChevronLeft size={16} />
                  {t('watch.prev')}
                </button>
                <span>{t('watch.of', { i: episodeIndex + 1, n: episodes.length })}</span>
                <button
                  type="button"
                  className="watch__next"
                  onClick={() => jump(1)}
                  disabled={episodeIndex < 0 || episodeIndex >= episodes.length - 1}
                >
                  {t('watch.next')}
                  <ChevronRight size={16} />
                </button>
              </div>
            ) : null}

            {!isSeries && saga ? (
              <div className="watch__naveps watch__naveps--saga">
                {sagaBefore ? (
                  <button type="button" onClick={() => pickSagaTitle(sagaBefore)}>
                    <ChevronLeft size={16} />
                    <span>{sagaBefore.title}</span>
                  </button>
                ) : null}
                {sagaAfter ? (
                  <button type="button" className="watch__next" onClick={() => pickSagaTitle(sagaAfter)}>
                    <span>{sagaAfter.title}</span>
                    <ChevronRight size={16} />
                  </button>
                ) : null}
              </div>
            ) : null}

            <Comments
              titleKey={
                isSeries
                  ? `tv:${detail?.id ?? item?.id}:${season || initialSeason || 1}:${
                      episode?.number ?? episode?.episode_number ?? initialEpisode ?? 1
                    }`
                  : `movie:${detail?.id ?? item?.id}`
              }
            />
            <ResponsiveBanner className="watch__comments-ad" />
          </section>

          <aside className="watch__side">
            {/* Banners justo arriba de la tabla. Si la red no entrega nada,
                el bloque queda a cero y la tabla no se mueve. */}
            {room && !room.error ? (
              <RoomPanel
                room={room}
                watching={itemKey({ id: streamId, media: isSeries ? 'tv' : 'movie', season, episode: episode?.number })}
                onEpisode={followRoomEpisode}
              />
            ) : null}
            {isSeries ? (
              <>
                <div className="watch__side-head">
                  <div>
                    <span className="eyebrow">{t('watch.episodes')}</span>
                    <h2>
                      {seasons.length
                        ? seasons.length === 1
                          ? t('title.seasonCountOne')
                          : t('title.seasonCount', { n: seasons.length })
                        : t('title.seasons')}
                    </h2>
                  </div>
                  {listEpisodes.length ? (
                    <span className="watch__side-count">{t('watch.eps', { n: listEpisodes.length })}</span>
                  ) : null}
                </div>

                <div className="watch__seasons">
                  {seasons.length ? (
                    seasons.length > 8 ? (
                      <div className="watch__picker" ref={pickerRef}>
                        <button
                          type="button"
                          className="watch__pick"
                          aria-expanded={seasonMenu}
                          data-tv-back=""
                          aria-haspopup="listbox"
                          onClick={() => setSeasonMenu(value => !value)}
                        >
                          <span className="watch__pick-label">
                            {t('title.seasons')} <strong>{listSeason ?? currentSeason?.number ?? 1}</strong>
                          </span>
                          <span className="watch__pick-count">
                            {currentSeason
                              ? t('watch.eps', { n: currentSeason.count })
                              : seasons.length === 1
                                ? t('title.seasonCountOne')
                                : t('title.seasonCount', { n: seasons.length })}
                          </span>
                          <ChevronDown size={15} className="watch__pick-caret" data-open={seasonMenu ? '' : undefined} />
                        </button>

                        {seasonMenu ? (
                          <div className="watch__pick-menu" role="listbox" aria-label={t('title.seasons')}>
                            {seasons.map(entry => (
                              <button
                                key={entry.number}
                                type="button"
                                role="option"
                                aria-selected={entry.number === listSeason}
                                className="watch__pick-opt"
                                data-on={entry.number === listSeason ? '' : undefined}
                                onClick={() => pickSeason(entry.number)}
                              >
                                <strong>T{entry.number}</strong>
                                <small>{t('watch.eps', { n: entry.count })}</small>
                              </button>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    ) : (
                      <RubberSegment
                        className="watch__segment"
                        items={seasons.map(entry => ({ value: String(entry.number), label: `T${entry.number}` }))}
                        value={listSeason !== null ? String(listSeason) : undefined}
                        onChange={value => pickSeason(Number(value))}
                        trackColor="rgba(120, 175, 255, 0.08)"
                        thumbColor="#2f6bdd"
                        textColor="rgba(220, 235, 255, 0.62)"
                        activeTextColor="#ffffff"
                        size="md"
                        radius={11}
                        inset={3}
                        aria-label={t('title.seasons')}
                      />
                    )
                  ) : (
                    <span className="watch__hint">
                      {loading ? <Loader2 className="spin" size={14} /> : null}
                      {t(loading ? 'watch.loadingSeasons' : 'watch.episodesEmpty')}
                    </span>
                  )}
                </div>

                {listEpisodes.length ? (
                  <AnimatedList
                    key={`${listSeason}-${listVersion}`}
                    items={listItems}
                    onItemSelect={(_, index) => pickListEpisode(index)}
                    initialSelectedIndex={browsing ? -1 : Math.max(0, episodeIndex)}
                    selectOnHover={false}
                    animation={lite ? 'none' : 'pop'}
                    theme="dark"
                    frame={false}
                    width="100%"
                    maxHeight={470}
                    radius={12}
                    gap={6}
                    displayScrollbar={false}
                    className="watch__episodes animated-list--episodes"
                  />
                ) : (
                  <p className="watch__hint">
                    {listLoading ? <Loader2 className="spin" size={14} /> : null}
                    {listLoading ? t('watch.loadingEpisodes') : listMessage}
                  </p>
                )}
                {saga ? <SagaQueue queue={saga} onPick={pickSagaTitle} lite={lite} brief /> : null}
                <AdPanel
                  className="watch__promo"
                  creative={AD_CREATIVES.square}
                  label={t('ads.label')}
                />
              </>
            ) : (
              <>
                {saga ? <SagaQueue queue={saga} onOrder={setSagaOrder} onPick={pickSagaTitle} lite={lite} /> : null}
                {/* Solo películas: anuncio arriba de recomendados (queda debajo del chat de la sala). */}
                <AdPanel
                  className="watch__promo watch__promo--top"
                  creative={AD_CREATIVES.square}
                  label={t('ads.label')}
                />
                <div className="watch__side-head">
                  <div>
                    <span className="eyebrow">Kinora</span>
                    <h2>{t('watch.related')}</h2>
                  </div>
                </div>

                {relatedLoading && !related.length ? (                    <p className="watch__hint">
                      <Loader2 className="spin" size={14} />
                      {t('watch.loadingRelated')}
                    </p>
                ) : related.length ? (
                  <div className="watch__related">
                    {related.slice(0, saga ? 5 : 9).map(entry => (
                      <button
                        key={`${entry.media}-${entry.id}`}
                        type="button"
                        className="watch__mini"
                        onClick={() => onOpenTitle?.(entry)}
                      >
                        <span className="watch__mini-art">
                          {entry.poster ? <img src={tmdbSize(entry.poster, 'w185')} alt="" loading="lazy" decoding="async" /> : null}
                        </span>
                        <span className="watch__mini-text">
                          <strong>{entry.title}</strong>
                          <small>
                            {entry.year ? `${entry.year} · ` : ''}
                            {entry.rating
                              ? `★ ${entry.rating.toFixed(1)}`
                              : entry.kind === 'tv'
                                ? t('home.series')
                                : entry.kind === 'anime'
                                  ? 'Anime'
                                  : t('home.movies')}
                          </small>
                        </span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="watch__hint">{t('watch.noRelated')}</p>
                )}
                <AdPanel
                  className="watch__promo"
                  creative={AD_CREATIVES.square}
                  label={t('ads.label')}
                />
              </>
            )}
          </aside>
        </div>
      </div>
    </main>
  );
}
