// Transmitir a un Chromecast / Google TV.
//
// La TV descarga el video por su cuenta: `/api/cast/start` cambia el permiso del
// navegador por un enlace propio de la TV, y esta página queda de control remoto.
// Se usa el receptor estándar de Google, que no necesita registro.

import { useEffect, useSyncExternalStore } from 'react';

const SDK = 'https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1';
const RECEIVER = 'CC1AD845';
const RESUME_FLAG = 'kinora:cast';

const IDLE = { available: false, unsupported: false, connected: false, connecting: false, device: '', media: null };
let state = IDLE;
let loading = null;
let player = null;
let controller = null;
const listeners = new Set();

const subscribe = listener => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
const publish = patch => {
  state = { ...state, ...patch };
  listeners.forEach(listener => listener());
};

/** Solo Chrome, Edge y derivados pueden transmitir; en las TV no tiene sentido. */
export function castSupported() {
  if (typeof window === 'undefined' || !window.chrome || !window.isSecureContext) return false;
  return !/; wv\)|smart-?tv|web0s|tizen|crkey|android tv|\bAFT/i.test(navigator.userAgent || '');
}

/** Enlace del reproductor → `{ p, k }`, o null si esa fuente no pasa por Kinora. */
export function castSource(entry) {
  for (const value of [entry?.proxy_url, entry?.url]) {
    if (!value) continue;
    try {
      const url = new URL(value, 'https://kinora.invalid');
      const p = url.searchParams.get('p');
      const k = url.searchParams.get('k');
      if (url.pathname === '/api/hls' && p && k !== null) return { p, k: Number(k) };
    } catch {
      /* no es una URL */
    }
  }
  return null;
}

/** El receptor de Google no abre MPEG-TS suelto; devuelve '' en ese caso. */
export function castContentType(entry) {
  const type = String(entry?.type || 'hls').toLowerCase();
  if (type === 'mp4' || type === 'video/mp4') return 'video/mp4';
  if (type === 'hls' || type === 'application/x-mpegurl') return 'application/x-mpegurl';
  return '';
}

function sync() {
  const { cast, chrome } = window;
  const context = cast.framework.CastContext.getInstance();
  const status = context.getCastState();
  const { CastState } = cast.framework;
  const session = context.getCurrentSession();
  const media = session?.getMediaSession();
  const connected = status === CastState.CONNECTED && Boolean(session);
  const active = connected && media && player.isMediaLoaded && media.playerState !== chrome.cast.media.PlayerState.IDLE;
  publish({
    available: status !== CastState.NO_DEVICES_AVAILABLE,
    connecting: status === CastState.CONNECTING,
    connected,
    device: connected ? session.getCastDevice()?.friendlyName || '' : '',
    media: active ? {
      tag: media.media?.customData?.tag || '',
      time: player.currentTime || 0,
      duration: player.duration || 0,
      paused: player.isPaused,
      buffering: player.playerState === chrome.cast.media.PlayerState.BUFFERING,
      volume: player.volumeLevel ?? 1,
      muted: player.isMuted,
      canSeek: player.canSeek,
    } : null,
  });
  try {
    if (connected) sessionStorage.setItem(RESUME_FLAG, '1');
    else if (status !== CastState.CONNECTING) sessionStorage.removeItem(RESUME_FLAG);
  } catch {
    /* sin almacenamiento: solo se pierde la reconexión al recargar */
  }
}

function loadSdk() {
  if (loading || !castSupported()) return loading;
  loading = new Promise(resolve => {
    window.__onGCastApiAvailable = ok => resolve(Boolean(ok && window.cast?.framework));
    const script = document.createElement('script');
    script.src = SDK;
    script.async = true;
    script.onerror = () => resolve(false);
    document.head.append(script);
  }).then(ok => {
    if (!ok) {
      publish({ unsupported: true });
      return;
    }
    const { cast, chrome } = window;
    const context = cast.framework.CastContext.getInstance();
    context.setOptions({
      receiverApplicationId: RECEIVER,
      autoJoinPolicy: chrome.cast.AutoJoinPolicy.ORIGIN_SCOPED,
    });
    player = new cast.framework.RemotePlayer();
    controller = new cast.framework.RemotePlayerController(player);
    context.addEventListener(cast.framework.CastContextEventType.CAST_STATE_CHANGED, sync);
    context.addEventListener(cast.framework.CastContextEventType.SESSION_STATE_CHANGED, sync);
    controller.addEventListener(cast.framework.RemotePlayerEventType.ANY_CHANGE, sync);
    sync();
  }).catch(error => {
    publish({ unsupported: true });
    console.warn('[cast] no disponible', error?.message);
  });
  return loading;
}

/** Recién cargado, el navegador tarda un momento en ver las TV de la red. */
function devicesSeen(wait = 2500) {
  if (state.available) return Promise.resolve();
  return new Promise(resolve => {
    const done = () => {
      clearTimeout(timer);
      off();
      resolve();
    };
    const timer = setTimeout(done, wait);
    const off = subscribe(() => state.available && done());
  });
}

/** Estado de la transmisión. `wanted` retrasa la carga del SDK hasta que hace falta. */
export function useCast(wanted) {
  const current = useSyncExternalStore(subscribe, () => state, () => IDLE);
  useEffect(() => {
    let resume = false;
    try {
      resume = sessionStorage.getItem(RESUME_FLAG) === '1';
    } catch {
      /* ignore */
    }
    if (wanted || resume) loadSdk();
  }, [wanted]);
  return current;
}

/** Abre el selector de dispositivos del navegador. false si la persona lo cierra. */
export async function connectCast() {
  await loadSdk();
  if (!window.cast?.framework) throw new Error('cast_unavailable');
  await devicesSeen();
  try {
    const error = await window.cast.framework.CastContext.getInstance().requestSession();
    if (!error) return true;
    if (error !== 'cancel') throw new Error(error);
  } catch (error) {
    if (error !== 'cancel') throw error instanceof Error ? error : new Error(String(error));
  }
  return false;
}

/** Manda una fuente a la TV conectada. Lanza un error si no se puede. */
export async function loadOnCast({ entry, tag, title, poster, live, time, fmp4, subtitle }) {
  const source = castSource(entry);
  const contentType = castContentType(entry);
  if (!source || !contentType) throw new Error('cast_unsupported');
  const response = await fetch('/api/cast/start', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...source, sub: Number(subtitle?.file_id) || 0 }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.ok) throw new Error(data.error || 'cast_failed');

  const session = window.cast.framework.CastContext.getInstance().getCurrentSession();
  if (!session) throw new Error('cast_disconnected');
  const { media: api, Image } = { media: window.chrome.cast.media, Image: window.chrome.cast.Image };
  const info = new api.MediaInfo(data.url, contentType);
  info.streamType = live ? api.StreamType.LIVE : api.StreamType.BUFFERED;
  info.customData = { tag };
  info.metadata = new api.GenericMediaMetadata();
  info.metadata.title = title || 'Kinora';
  if (poster) info.metadata.images = [new Image(new URL(poster, window.location.href).href)];
  if (fmp4) {
    info.hlsSegmentFormat = 'fmp4';
    info.hlsVideoSegmentFormat = 'fmp4';
  }
  const request = new api.LoadRequest(info);
  request.autoplay = true;
  if (!live && time > 0) request.currentTime = time;
  if (data.subtitles) {
    const track = new api.Track(1, api.TrackType.TEXT);
    track.trackContentId = data.subtitles;
    track.trackContentType = 'text/vtt';
    track.subtype = api.TextTrackType.SUBTITLES;
    track.name = subtitle.label || subtitle.language || 'Subs';
    track.language = String(subtitle.language || 'es').slice(0, 8);
    info.tracks = [track];
    request.activeTrackIds = [1];
  }
  const error = await session.loadMedia(request);
  if (error) throw new Error(String(error));
}

export const castControls = {
  toggle: () => controller?.playOrPause(),
  seek(seconds) {
    if (!controller || !player.canSeek) return;
    player.currentTime = Math.max(0, player.duration ? Math.min(seconds, player.duration - 1) : seconds);
    controller.seek();
  },
  volume(level) {
    if (!controller) return;
    player.volumeLevel = Math.min(1, Math.max(0, level));
    controller.setVolumeLevel();
    if (level > 0 && player.isMuted) controller.muteOrUnmute();
  },
  mute: () => controller?.muteOrUnmute(),
  stop: () => window.cast?.framework.CastContext.getInstance().endCurrentSession(true),
};
