import { bufferedAhead, landsAfterGap } from './playbackBuffer';

const RESERVE_SECONDS = 10;
const EXTRA_WAIT_MS = 6_000;
const SLOW_FIRST_BYTE_MS = 2_500;

export function prepareHlsPlayback(hls, events, video, onPreparing, play) {
  const loading = new Map();
  let requested = false;
  let slow = false;
  let closed = false;
  let timer;
  let waitExpired = false;

  const expireLater = () => {
    timer ??= setTimeout(() => {
      waitExpired = true;
      tryPlay();
    }, EXTRA_WAIT_MS);
  };

  const tryPlay = () => {
    if (!requested || closed) return;
    // Si la posición guardada cae en un hueco del búfer, el seek no termina
    // hasta reproducir: hls.js solo salta huecos con el video en marcha.
    const inGap = video.seeking && landsAfterGap(video.buffered, video.currentTime);
    if (!waitExpired && !inGap && (video.seeking || (video.readyState < 3 && !video.buffered.length))) {
      if (video.seeking) expireLater();
      return;
    }
    const now = performance.now();
    const delayed = slow || [...loading.values()].some(({ at }) => now - at >= SLOW_FIRST_BYTE_MS);
    const reserve = Math.min(RESERVE_SECONDS, Math.max(0, video.duration - video.currentTime - 0.15));
    if (!waitExpired && !inGap && delayed && Number.isFinite(video.duration) && bufferedAhead(video.buffered, video.currentTime, 0.1) < reserve) {
      expireLater();
      return;
    }
    dispose();
    play();
  };

  const trackable = frag => Number.isFinite(frag?.sn) && (frag.type === 'main' || frag.type === 'audio');
  const onLoading = (_, { frag }) => {
    if (trackable(frag)) loading.set(frag.type, { frag, at: performance.now() });
  };
  const onAborted = (_, { frag }) => {
    if (frag && loading.get(frag.type)?.frag === frag) loading.delete(frag.type);
  };
  const onLoaded = (_, data) => {
    const { frag, part } = data;
    if (!trackable(frag)) return;
    onAborted(null, data);
    const timing = (part || frag).stats?.loading;
    if (!timing) return;
    slow ||= timing.first - timing.start >= SLOW_FIRST_BYTE_MS
      || timing.end - timing.start >= Math.max(SLOW_FIRST_BYTE_MS, frag.duration * 1000);
  };

  const hlsListeners = [
    [events.FRAG_LOADING, onLoading],
    [events.FRAG_LOADED, onLoaded],
    [events.FRAG_LOAD_EMERGENCY_ABORTED, onAborted],
    [events.FRAG_BUFFERED, tryPlay],
  ];
  hlsListeners.forEach(([event, listener]) => hls.on(event, listener));
  video.addEventListener('canplay', tryPlay);
  video.addEventListener('seeked', tryPlay);

  function dispose() {
    if (closed) return;
    closed = true;
    clearTimeout(timer);
    hlsListeners.forEach(([event, listener]) => hls.off(event, listener));
    video.removeEventListener('canplay', tryPlay);
    video.removeEventListener('seeked', tryPlay);
    if (requested) onPreparing(false);
  }

  return {
    start() {
      if (closed || requested) return;
      requested = true;
      onPreparing(true);
      tryPlay();
    },
    dispose,
  };
}
