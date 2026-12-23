// Reloj compartido de la sala de amigos.
//
// El vídeo no pasa por Kinora: cada quien pide sus segmentos al CDN. Lo que se
// comparte es el mando: el host da play, pausa o salta de minuto y el servidor
// guarda «en qué segundo va». Los invitados calculan la posición con ese dato y
// se corrigen solos, así que no hace falta mandar latidos cada segundo.

const VIDEO_SELECTOR = '.stream-player video, .watch video, .tv__screen video, video';

/** Desfase tolerado antes de mover el vídeo del invitado (segundos). */
export const DRIFT = 2.5;
/** Cada cuánto el host recuerda su posición (ms), por si alguien se reengancha. */
const HEARTBEAT = 15000;

export function findVideo() {
  if (typeof document === 'undefined') return null;
  return document.querySelector(VIDEO_SELECTOR);
}

/** Segundos mínimos entre dos saltos automáticos del mismo invitado. */
const SEEK_COOLDOWN = 5000;
/** Salto del host menor a esto (s) respecto a lo ya publicado no se reenvía. */
const HOST_SEEK_MIN = 1.5;

/**
 * Anota el desfase entre el reloj de este navegador y el del servidor.
 * `updatedAt` viene en hora del servidor: sin esta corrección, un reloj
 * adelantado o atrasado hace que el invitado calcule un segundo equivocado.
 */
export function withSkew(state, received = Date.now()) {
  if (!state) return state;
  const server = Number(state.serverTime);
  return { ...state, clockSkew: server ? received - server : 0 };
}

/** Segundo en el que debería ir el invitado ahora mismo. */
export function targetPosition(state, now = Date.now()) {
  if (!state) return null;
  const base = Number(state.position) || 0;
  if (!state.playing) return base;
  const local = now - (Number(state.clockSkew) || 0);
  const since = Number(state.updatedAt) || local;
  return base + Math.max(0, (local - since) / 1000);
}

export function formatClock(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  const pad = value => String(value).padStart(2, '0');
  return hours ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${minutes}:${pad(rest)}`;
}

/**
 * Controla el <video> de la página según el estado de la sala.
 *
 * - Host: escucha play/pausa/salto y los publica; además late con su posición.
 * - Invitado: aplica lo que llega y corrige la deriva cada segundo.
 */
export function createWatchParty({ send, onBlocked, onChange }) {
  let host = false;
  let state = null;
  let timer = 0;
  let lastBeat = 0;
  let video = null;
  let muted = false;
  let lastSeekAt = 0;
  let sent = null;

  const emit = (action, position) => {
    if (!send) return;
    sent = { playing: action === 'play' || (action === 'seek' && sent?.playing), position, at: Date.now() };
    send({ t: 'playback', action, position });
  };

  // Mientras se transmite a una TV el video de la página está parado a propósito:
  // ni se publica esa pausa a la sala ni se le obliga a seguir al host.
  const casting = () => Boolean(findVideo()?.dataset?.casting);

  const onPlay = () => {
    if (!host || casting()) return;
    emit('play', findVideo()?.currentTime || 0);
    lastBeat = Date.now();
  };
  const onPause = () => {
    if (!host || casting()) return;
    emit('pause', findVideo()?.currentTime || 0);
    // El invitado recibe la pausa con el segundo exacto.
  };
  const onSeeked = () => {
    if (!host) return;
    const node = findVideo();
    if (!node || casting()) return;
    // Los ajustes internos del reproductor (HLS salta huecos) no son un salto
    // del host: si cae donde ya íbamos, no se publica.
    if (sent) {
      const projected = sent.position + (sent.playing ? (Date.now() - sent.at) / 1000 : 0);
      if (Math.abs(node.currentTime - projected) < HOST_SEEK_MIN) return;
    }
    emit('seek', node.currentTime);
  };

  const EVENTS = ['play', 'pause', 'seeked', 'loadedmetadata'];

  const handlers = {
    play: onPlay,
    pause: onPause,
    seeked: onSeeked,
    // Al cargar el vídeo, el host publica dónde está (los invitados que ya
    // estaban dentro se enteran igual que el que acaba de entrar).
    loadedmetadata: () => {
      if (!host) return;
      const node = findVideo();
      if (node) emit(node.paused ? 'pause' : 'play', node.currentTime || 0);
    },
  };

  const unbind = () => {
    if (!video) return;
    EVENTS.forEach(event => {
      video.removeEventListener(event, handlers[event]);
    });
    video = null;
  };

  const bind = () => {
    const node = findVideo();
    if (!node || node === video) return;
    unbind();
    video = node;
    lastSeekAt = 0;
    EVENTS.forEach(event => {
      video.addEventListener(event, handlers[event]);
    });
  };

  const enforce = () => {
    if (host || casting()) return;
    const node = findVideo();
    const target = targetPosition(state);
    if (!node || target == null || node.readyState < 1) return;
    if (Number.isFinite(node.duration) && node.duration > 0 && target > node.duration) {
      // Fuera del contenido (otra copia o el final): no se fuerza nada.
      return;
    }
    // Mientras el vídeo salta o carga, currentTime ya vale «target» pero no
    // avanza; el objetivo sí. Corregir ahí provoca el bucle de saltos.
    const busy = node.seeking || node.readyState < 3;
    const now = Date.now();
    if (!busy && now - lastSeekAt > SEEK_COOLDOWN && Math.abs((node.currentTime || 0) - target) > DRIFT) {
      lastSeekAt = now;
      try {
        node.currentTime = target;
      } catch {
        /* metadatos todavía sin cargar */
      }
    }
    if (state.playing && node.paused) {
      const played = node.play();
      if (played?.catch) {
        played.catch(() => {
          // El navegador exige un gesto del usuario para arrancar el audio.
          if (!muted) {
            muted = true;
            onBlocked?.(node);
          }
        });
      }
    } else if (!state.playing && !node.paused) {
      node.pause();
    }
  };

  const tick = () => {
    bind();
    if (host) {
      const node = findVideo();
      if (!node || node.paused) return;
      if (Date.now() - lastBeat >= HEARTBEAT) {
        lastBeat = Date.now();
        emit('play', node.currentTime || 0);
      }
      return;
    }
    enforce();
  };

  return {
    start(initial, isHost) {
      state = withSkew(initial) || null;
      host = Boolean(isHost);
      bind();
      window.clearInterval(timer);
      timer = window.setInterval(tick, 1000);
      if (!host) enforce();
    },
    setHost(next) {
      host = Boolean(next);
      if (host) {
        unbind();
        bind();
      }
    },
    apply(next) {
      if (!next) return;
      state = withSkew(next);
      muted = false;
      lastSeekAt = 0; // una orden nueva del host sí se obedece de inmediato
      onChange?.(state);
      if (!host) enforce();
    },
    /** El invitado pidió permiso al navegador (clic en «Unirme»). */
    kick() {
      const node = findVideo();
      if (!node) return;
      muted = false;
      node.play().catch(() => {});
      enforce();
    },
    stop() {
      window.clearInterval(timer);
      timer = 0;
      unbind();
      state = null;
      host = false;
    },
  };
}
