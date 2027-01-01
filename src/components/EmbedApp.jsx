import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import StableStreamPlayer from './StableStreamPlayer';
import EmbedPlayer from './EmbedPlayer';
import SiteGate from './SiteGate';
import { api, isPlaybackVerificationError, reportPlaybackStarted } from '../lib/media';
import { createNextSource } from '../lib/nextSource';
import { AUDIO_LANGS, normalizeAudioLang, labelForLang } from '../lib/audioLangs';
import { embedText, parseEmbedPath } from '../lib/embedRoute';
import { isUpcoming } from '../lib/release';
import { useI18n, useT } from '../i18n';
import './EmbedApp.css';

const EMPTY = [];
const STREAM_REQUEST_TIMEOUT = 55_000;

function enSandbox() {
  if (typeof window === 'undefined' || window.self === window.top) return false;
  if (window.origin === 'null') return true;
  try {
    window.document.domain = window.document.domain;
  } catch (error) {
    return Boolean(error && error.name === 'SecurityError');
  }
  return false;
}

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

function languageNotice(t, data) {
  if (!data?.ok) return '';
  if (data.subs_lang) return t('player.noticeSubtitled', { lang: labelForLang(data.requested_lang, t) });
  if (data.sibling_es) return t('player.noticeOnlySpanish', { lang: labelForLang(data.lang, t) });
  return '';
}

/**
 * Página de reproducción para el iframe público de Kinora.
 * Reutiliza el mismo StreamPlayer (controles, ajustes, audio, subtítulos,
 * proveedores, Chromecast, pantalla completa) y el EmbedPlayer de respaldo.
 */
export default function EmbedApp() {
  const { t, locale } = useI18n();
  const route = useMemo(
    () => parseEmbedPath(window.location.pathname, window.location.search),
    []
  );
  const sandboxed = useMemo(() => enSandbox(), []);
  const isSeries = Boolean(route?.isSeries);
  const media = route?.media || 'movie';

  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(Boolean(route));
  const [detailError, setDetailError] = useState('');
  const [detailRetry, setDetailRetry] = useState(0);

  const [season, setSeason] = useState(route?.season ?? null);
  const [seasonData, setSeasonData] = useState(null);
  const [seasonRetry, setSeasonRetry] = useState(0);
  const [pickedEpisode, setPickedEpisode] = useState(null);

  const [audioLang, setAudioLang] = useState(route?.audioLang || 'es-MX');
  const [streamData, setStreamData] = useState(null);
  const [streamLoading, setStreamLoading] = useState(false);
  const [gateReady, setGateReady] = useState(false); // verificación de entrada resuelta
  const [streamError, setStreamError] = useState('');
  const [retryLookup, setRetryLookup] = useState(0);
  const [freshLookup, setFreshLookup] = useState(0);
  const [settledLookup, setSettledLookup] = useState(null);
  const [started, setStarted] = useState(false);
  const [dubKey, setDubKey] = useState('');
  const [providerSlots, setProviderSlots] = useState([]);
  const [activeSlot, setActiveSlot] = useState(null);
  const [providerBusy, setProviderBusy] = useState(false);

  const streamToken = useRef(0);
  const streamRequest = useRef(null);
  const providerSeq = useRef(0);
  const providerRenewal = useRef(null);
  const [nextSource] = useState(createNextSource);
  const playbackTrace = useRef(null);

  const getPlaybackTrace = useCallback(() => {
    if (playbackTrace.current === null) {
      const bytes = window.crypto?.getRandomValues(new Uint8Array(8));
      playbackTrace.current = bytes
        ? Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
        : '';
    }
    return playbackTrace.current;
  }, []);

  // Ficha del título: título, imdb_id, póster y temporadas.
  useEffect(() => {
    if (!route || sandboxed) return undefined;
    const controller = new AbortController();
    let active = true;
    setDetailLoading(true);
    setDetailError('');
    setDetail(null);
    api('/api/detail', { id: route.id, media: route.media, audio: 'sub' }, controller.signal)
      .then(data => {
        if (active) setDetail(data);
      })
      .catch(() => {
        if (active) setDetailError('detail');
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [route, sandboxed, detailRetry]);

  useEffect(() => {
    if (detail?.title) document.title = detail.title;
  }, [detail?.title]);

  const seasons = useMemo(
    () => (detail?.seasons ?? []).filter(entry => !isUpcoming(entry.air_date)),
    [detail?.seasons]
  );

  // En series sin temporada en la dirección se abre la primera disponible.
  useEffect(() => {
    if (!isSeries || !detail || sandboxed) return;
    if (season === null) setSeason(seasons[0]?.number ?? 1);
  }, [isSeries, detail, season, seasons, sandboxed]);

  const seasonMissing = isSeries && Boolean(detail) && season !== null
    && !seasons.some(entry => entry.number === season);
  const activeSeasonData = seasonData?.number === season ? seasonData : null;
  const episodes = activeSeasonData?.episodes || EMPTY;
  const episode = activeSeasonData ? pickedEpisode : null;
  const seasonError = activeSeasonData?.error ? embedText(locale, 'otro').join('. ') : '';
  const episodeMissing = Boolean(activeSeasonData?.missingEpisode);

  // Episodios de la temporada activa.
  useEffect(() => {
    if (!isSeries || !detail?.id || season === null || seasonMissing || sandboxed) return undefined;
    const controller = new AbortController();
    let active = true;
    const deadline = setTimeout(() => controller.abort(), 15_000);
    setSeasonData(null);
    setPickedEpisode(null);
    api('/api/season', { id: detail.id, season, audio: 'sub' }, controller.signal)
      .then(data => {
        if (!active) return;
        const list = (Array.isArray(data?.episodes) ? data.episodes : [])
          .filter(entry => !isUpcoming(entry.air_date));
        const wanted = route?.episode;
        const match = wanted != null ? list.find(entry => entry.number === wanted) : list[0];
        if (wanted != null && !match) {
          setSeasonData({ number: season, episodes: list, missingEpisode: true });
          setPickedEpisode(null);
        } else {
          setSeasonData({ number: season, episodes: list });
          setPickedEpisode(match ?? null);
        }
      })
      .catch(() => {
        if (active) setSeasonData({ number: season, episodes: EMPTY, error: true });
      })
      .finally(() => clearTimeout(deadline));
    return () => {
      active = false;
      clearTimeout(deadline);
      controller.abort();
    };
  }, [isSeries, detail?.id, season, seasonMissing, seasonRetry, route?.episode, sandboxed]);

  const streamId = detail?.id ?? null;
  const imdbId = detail?.imdb_id || null;
  const episodeNumber = episode?.number ?? null;
  const canResolve = Boolean(streamId && (!isSeries || (season !== null && episodeNumber !== null)));
  const lookupKey = JSON.stringify([
    streamId, imdbId, isSeries, season, episodeNumber, audioLang, retryLookup, freshLookup
  ]);
  const waitingForStream = canResolve && settledLookup !== lookupKey;
  const episodeLoading = isSeries && Boolean(detail) && season !== null
    && !seasonMissing && !activeSeasonData && !sandboxed;
  const lookupFailed = canResolve && !waitingForStream && !streamLoading
    && !streamData?.ok && !streamData?.embeds?.length;

  // Resolución del stream con el backend de Kinora (mismo que /watch).
  useEffect(() => {
    const token = ++streamToken.current;
    streamRequest.current?.abort();
    if (!route || sandboxed) return undefined;
    if (!canResolve || !streamId) {
      setStreamData(null);
      setStreamError('');
      setStreamLoading(false);
      setSettledLookup(null);
      setProviderSlots(EMPTY);
      setActiveSlot(null);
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
    // Buscar antes de verificar gastaría el intento y pediría un segundo captcha.
    if (!gateReady) return undefined;

    const params = {
      id: streamId,
      media: isSeries ? 'tv' : 'movie',
      lang: audioLang,
      trace: getPlaybackTrace(),
      imdb: imdbId || undefined,
      report_missing: '1',
      auto: '1'
    };
    if (isSeries) {
      params.season = season;
      params.episode = episodeNumber;
    }
    if (retryLookup) params.nocache = '1';

    let deadline = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
    const startDeadline = () => {
      clearTimeout(deadline);
      deadline = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
    };
    api('/api/stream', params, controller.signal, {
      discreet: true,
      onRequest: startDeadline,
      onVerification: () => clearTimeout(deadline)
    })
      .then(data => {
        if (token !== streamToken.current) return;
        setStreamData(data);
        if (data?.ok) {
          providerSeq.current = 1;
          setProviderSlots([{ id: 1, data, at: Date.now() }]);
          setActiveSlot(1);
          setStreamError('');
        } else {
          setStreamError(lookupMessage(t, data, audioLang, isSeries));
        }
      })
      .catch(error => {
        if (token !== streamToken.current) return;
        setStreamData(null);
        setStreamError(lookupMessage(t, error, audioLang, isSeries, controller.signal.aborted));
      })
      .finally(() => {
        clearTimeout(deadline);
        if (token === streamToken.current) {
          setSettledLookup(lookupKey);
          setStreamLoading(false);
        }
      });

    return () => {
      streamToken.current += 1;
      nextSource.drop();
      clearTimeout(deadline);
      controller.abort();
    };
  }, [
    gateReady, route, sandboxed, canResolve, streamId, imdbId, isSeries, season, episodeNumber,
    audioLang, lookupKey, retryLookup, freshLookup, t, getPlaybackTrace, nextSource
  ]);

  const beginPlayback = () => {
    if (started) return;
    setStarted(true);
    reportPlaybackStarted();
    const found = providerSlots.find(entry => entry.id === activeSlot);
    const ttl = (Number(found?.data?.playback_ttl) || 300) * 1000;
    if (found && Date.now() - found.at > ttl - 10_000) setFreshLookup(value => value + 1);
  };

  // «Cambiar de proveedor»: mismo título e idioma, otro servidor.
  const lastToken = providerSlots[providerSlots.length - 1]?.data.alt_token || streamData?.alt_token;
  const findNext = signal => api('/api/stream', {
    id: streamId,
    media: isSeries ? 'tv' : 'movie',
    lang: audioLang,
    trace: getPlaybackTrace(),
    imdb: imdbId || undefined,
    season: isSeries ? season : undefined,
    episode: isSeries ? episodeNumber : undefined,
    alt: lastToken,
    auto: '1',
  }, signal);
  const prepareSwitch = () => {
    if (canResolve && !providerBusy) nextSource.prepare(lastToken, findNext);
  };
  const switchProvider = async () => {
    if (providerBusy || providerRenewal.current || !streamId) return false;
    const token = streamToken.current;
    setProviderBusy(true);
    try {
      const data = await nextSource.take(lastToken, findNext);
      if (token !== streamToken.current) return false;
      const next = data?.ok ? data.streams || [] : [];
      const current = streamData?.streams || [];
      const keyOf = list => list.map(entry => entry.proxy_url || entry.url || '').join(';;');
      if (!next.length || keyOf(next) === keyOf(current)) return false;
      const slotId = providerSeq.current + 1;
      providerSeq.current = slotId;
      setProviderSlots(list => [...list, { id: slotId, data, at: Date.now() }]);
      setActiveSlot(slotId);
      setStreamError('');
      setStreamData(data);
      return true;
    } catch {
      return false;
    } finally {
      setProviderBusy(false);
    }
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
        imdb: imdbId || undefined,
        season: isSeries ? season : undefined,
        episode: isSeries ? episodeNumber : undefined,
        renew: data.alt_token
      }, controller.signal, {
        onRequest: startDeadline,
        onVerification: () => clearTimeout(timer)
      });
      if (controller.signal.aborted || token !== streamToken.current
          || !result?.ok || !result.streams?.length) return null;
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

  // Volver a un proveedor ya cargado, renovando el permiso si caducó.
  const selectProvider = async slotId => {
    const slot = providerSlots.find(entry => entry.id === slotId);
    if (!slot || providerBusy || providerRenewal.current) return false;
    const ttl = (Number(slot.data?.playback_ttl) || 60) * 1000;
    const stale = Date.now() - slot.at > Math.max(15_000, ttl - 10_000);
    let data = slot.data;
    if (stale) {
      data = await renewSource(data);
      if (!data) return false;
      setProviderSlots(slots => slots.map(entry => (
        entry.id === slotId ? { id: slotId, data, at: Date.now() } : entry
      )));
    }
    setStreamError('');
    setActiveSlot(slotId);
    setStreamData(data);
    return true;
  };

  // Reintento manual o cuando el player agota las fuentes.
  const retrySource = async ({ reason } = {}) => {
    if (!canResolve || streamLoading || waitingForStream) return false;
    if (reason !== 'startup_exhaust' && reason !== 'mid_play_exhaust') {
      setRetryLookup(value => value + 1);
      return true;
    }
    const token = streamToken.current;
    const controller = new AbortController();
    streamRequest.current?.abort();
    streamRequest.current = controller;
    let deadline = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
    const startDeadline = () => {
      clearTimeout(deadline);
      deadline = setTimeout(() => controller.abort(), STREAM_REQUEST_TIMEOUT);
    };
    setStreamLoading(true);
    setStreamError('');
    try {
      const data = await api('/api/stream', {
        id: streamId,
        media: isSeries ? 'tv' : 'movie',
        lang: audioLang,
        trace: getPlaybackTrace(),
        imdb: imdbId || undefined,
        season: isSeries ? season : undefined,
        episode: isSeries ? episodeNumber : undefined,
        alt: streamData?.alt_token || undefined,
        nocache: '1'
      }, controller.signal, {
        onRequest: startDeadline,
        onVerification: () => clearTimeout(deadline)
      });
      if (token !== streamToken.current) return false;
      setStreamData(data);
      if (data?.ok) {
        const slotId = providerSeq.current + 1;
        providerSeq.current = slotId;
        setProviderSlots(list => [...list, { id: slotId, data, at: Date.now() }]);
        setActiveSlot(slotId);
        setStreamError('');
        return true;
      }
      setStreamError(lookupMessage(t, data, audioLang, isSeries));
      return false;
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

  const retryAll = options => {
    if (detailError) {
      setDetailRetry(value => value + 1);
      return true;
    }
    if (activeSeasonData?.error || activeSeasonData?.missingEpisode) {
      setSeasonRetry(value => value + 1);
      return true;
    }
    return retrySource(options);
  };

  useEffect(() => () => {
    providerRenewal.current?.abort();
  }, []);

  const errorText = (() => {
    if (detailError) return embedText(locale, 'titulo_no_encontrado').join('. ');
    if (seasonMissing) return embedText(locale, 'temporada_no_encontrada').join('. ');
    if (episodeMissing) return embedText(locale, 'episodio_no_encontrado').join('. ');
    if (seasonError) return seasonError;
    return streamError || t('player.unavailable');
  })();

  const embedFallback = started && !waitingForStream && !streamLoading
    && (!isSeries || episode) && streamData?.embeds?.length
    && (!streamData.ok || dubKey === lookupKey) ? streamData.embeds : null;
  const dubOffer = started && !waitingForStream && !streamLoading
    && streamData?.ok && streamData.embeds?.length > 0 && dubKey !== lookupKey;
  const playbackRequested = started;
  const loadingText = detailLoading && !started
    ? t('common.loading')
    : playbackRequested && (streamLoading || waitingForStream || episodeLoading)
      ? t('player.searchingSources')
      : '';
  const canRetry = Boolean(detailError || activeSeasonData?.error || activeSeasonData?.missingEpisode || canResolve);
  const poster = isSeries && episode
    ? episode.still || detail?.backdrop || detail?.poster
    : detail?.backdrop || detail?.poster;
  const playerTitle = [detail?.title, isSeries && episode ? `${season}x${String(episode.number).padStart(2, '0')}` : '']
    .filter(Boolean).join(' · ');

  if (sandboxed || !route) {
    const [titulo, texto] = embedText(locale, sandboxed ? 'sandbox' : 'parametros_invalidos');
    return (
      <main className="embed-app embed-app--error">
        <div className="embed-app__error">
          <h1>{titulo}</h1>
          <p>{texto}</p>
        </div>
      </main>
    );
  }

  return (
    <main className="embed-app">
      <SiteGate discreet onReady={() => setGateReady(true)} />
      {embedFallback ? (
        <div className="embed-app__fallback">
          <EmbedPlayer
            embeds={embedFallback}
            title={playerTitle || 'Kinora'}
            audioLang={audioLang}
            availableLangs={AUDIO_LANGS}
            onAudioLangChange={code => setAudioLang(normalizeAudioLang(code))}
          />
        </div>
      ) : (
        <StableStreamPlayer
          streams={!waitingForStream && (!isSeries || episode) && streamData?.ok ? streamData.streams || EMPTY : EMPTY}
          poster={poster || ''}
          title={playerTitle || 'Kinora'}
          autoPlay={false}
          loading={detailLoading || episodeLoading || streamLoading || waitingForStream}
          loadingText={loadingText}
          onRequestStreams={!playbackRequested && !lookupFailed && !detailError && !seasonMissing
            && !episodeMissing && !seasonError ? beginPlayback : null}
          emptyText={errorText}
          tmdbId={detail?.id ?? null}
          imdbId={imdbId}
          mediaType={media}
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
          onAudioLangChange={code => setAudioLang(normalizeAudioLang(code))}
          subsLang={(streamData?.ok && streamData.subs_lang) || ''}
          externalSubs={Boolean(streamData?.ok && streamData.external_subs)}
          notice={languageNotice(t, streamData)}
          initialTime={0}
          onReResolve={canRetry ? retryAll : null}
        />
      )}
      {dubOffer ? (
        <button
          type="button"
          className="embed-player__switch embed-app__switch"
          onClick={() => setDubKey(value => (value === lookupKey ? '' : lookupKey))}
        >
          {t(embedFallback ? 'player.embedBack' : 'player.embedDub', {
            lang: labelForLang(streamData.requested_lang || audioLang, t)
          })}
        </button>
      ) : null}
    </main>
  );
}
