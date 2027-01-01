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

/** Por debajo de esto (s) no se corrige nada; hasta DRIFT se alcanza a los demás acelerando un poco, sin salto. */
const SOFT_DRIFT = 0.4;
const SOFT_RATE = 0.06;
/** Con el video en pausa todos deben ver el mismo cuadro. */
const PAUSED_DRIFT = 1;
/** Un video recién cargado arranca en 0 y salta a su minuto: hasta entonces el host no publica (ms). */
const SETTLE = 2500;
/** El host sin avanzar este tiempo (ms) está cargando: la sala lo espera. */
const STALL = 2500;
/** Lo más que se adelanta un salto para compensar lo que tarda en cargar (s). */
const MAX_LEAD = 8;

/** Milisegundos mínimos entre dos saltos automáticos del mismo invitado. */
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
  return base + Math.max(0, (local - since) / 1000) * (Number(state.rate) || 1);
}

export function formatClock(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  const pad = value => String(value).padStart(2, '0');
  return hours ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${minutes}:${pad(rest)}`;
}

/** Identifica lo que se está viendo: los minutos de un capítulo no valen para otro. */
export function itemKey({ id, media, season, episode } = {}) {
  if (!/^\d+$/.test(String(id ?? ''))) return '';
  if (media !== 'tv') return `movie:${id}`;
  return season != null && episode != null ? `tv:${id}:${season}:${episode}` : '';
}

/** Temporada y capítulo de `key` si es otro capítulo de la misma serie que `own`. */
export function otherEpisode(key, own) {
  const [media, id, season, episode] = String(key || '').split(':');
  if (media !== 'tv' || key === own || !String(own || '').startsWith(`tv:${id}:`)) return null;
  return { season: Number(season), episode: Number(episode) };
}

/**
 * Controla el <video> de la página según el estado de la sala.
 *
 * - Host: escucha play/pausa/salto y los publica; cada segundo comprueba que lo
 *   publicado siga siendo cierto (cargas, cortes, cambio de servidor) y lo corrige.
 * - Invitado: aplica lo que llega y corrige la deriva cada segundo.
 * - Con `setFollow(false)` el invitado ve por su cuenta hasta que vuelva.
 */
export function createWatchParty({ send, onBlocked, onChange, onEpisode, getVideo = findVideo, nudge = true }) {
  let host = false;
  let follow = true;
  let state = null;
  let item = '';
  let timer = 0;
  let video = null;
  let muted = false;
  let lastSeekAt = 0;
  let seeking = 0; // cuándo empezó el salto en curso
  let lead = 0;
  let nudged = false;
  let sent = null;
  let settleUntil = 0;
  let loading = false; // se cambió de capítulo y el video que hay aún es el anterior
  let moved = { at: 0, time: -1 };

  const rateOf = node => Number(node?.playbackRate) || 1;
  const emit = (playing, node, action = playing ? 'play' : 'pause') => {
    if (!send) return;
    const position = node?.currentTime || 0;
    sent = { playing, position, rate: rateOf(node), at: Date.now(), item };
    send({ t: 'playback', action, position, rate: sent.rate, item });
  };
  const projected = () => sent.position + (sent.playing ? ((Date.now() - sent.at) / 1000) * sent.rate : 0);

  // Mientras se transmite a una TV el video de la página está parado a propósito:
  // ni se publica esa pausa a la sala ni se le obliga a seguir al host.
  const casting = () => Boolean(getVideo()?.dataset?.casting);
  const quiet = () => !host || loading || casting() || Date.now() < settleUntil;

  const handlers = {
    play: () => !quiet() && emit(true, getVideo()),
    // El invitado recibe la pausa con el segundo exacto.
    pause: () => !quiet() && emit(false, getVideo()),
    ratechange: () => !quiet() && sent && rateOf(getVideo()) !== sent.rate && emit(sent.playing, getVideo()),
    seeked: () => {
      const node = getVideo();
      if (quiet() || !node) return;
      // Los ajustes internos del reproductor (HLS salta huecos) no son un salto
      // del host: si cae donde ya íbamos, no se publica.
      if (sent && Math.abs(node.currentTime - projected()) < HOST_SEEK_MIN) return;
      emit(!node.paused, node);
    },
    loadedmetadata: () => {
      loading = false;
      settleUntil = Date.now() + SETTLE;
      moved = { at: settleUntil, time: -1 };
    },
  };
  const EVENTS = Object.keys(handlers);

  const unbind = () => {
    if (!video) return;
    EVENTS.forEach(event => video.removeEventListener(event, handlers[event]));
    video = null;
  };

  const bind = () => {
    const node = getVideo();
    if (!node || node === video) return;
    unbind();
    video = node;
    if (node.readyState >= 1) loading = false;
    lastSeekAt = 0;
    seeking = 0;
    moved = { at: Date.now(), time: -1 };
    EVENTS.forEach(event => video.addEventListener(event, handlers[event]));
  };

  const setRate = (node, rate) => {
    if (Math.abs(rateOf(node) - rate) > 0.001) node.playbackRate = rate;
  };
  const calm = () => {
    const node = getVideo();
    if (nudged && node) setRate(node, Number(state?.rate) || 1);
    nudged = false;
  };

  const enforce = () => {
    if (host || !follow || loading || casting() || !state?.host) return;
    // Otro título u otro capítulo: sus minutos no sirven aquí.
    if (state.item && item && state.item !== item) return calm();
    const node = getVideo();
    const target = targetPosition(state);
    if (!node || target == null || node.readyState < 1) return;
    if (Number.isFinite(node.duration) && node.duration > 0 && target > node.duration) {
      // Fuera del contenido (otra copia o el final): no se fuerza nada.
      return;
    }
    const now = Date.now();
    const rate = Number(state.rate) || 1;
    // Mientras el vídeo salta o carga, currentTime ya vale «target» pero no
    // avanza; el objetivo sí. Corregir ahí provoca el bucle de saltos.
    const busy = node.seeking || node.readyState < 3;
    if (!busy && seeking) {
      // Lo que tardó en cargar este salto se le suma al siguiente: en una
      // conexión lenta, si no, se llega tarde siempre y no para de saltar.
      if (state.playing) lead = Math.min(MAX_LEAD, Math.max(0, (now - seeking) / 1000 - 1)); // se mira una vez por segundo
      seeking = 0;
    }
    const drift = (node.currentTime || 0) - target;
    if (!busy) {
      if (Math.abs(drift) > (state.playing ? DRIFT : PAUSED_DRIFT)) {
        if (now - lastSeekAt > SEEK_COOLDOWN) {
          lastSeekAt = now;
          seeking = now;
          const ahead = target + (state.playing ? lead * rate : 0);
          try {
            node.currentTime = node.duration > 0 ? Math.min(ahead, node.duration) : ahead;
          } catch {
            /* metadatos todavía sin cargar */
          }
        }
        setRate(node, rate);
        nudged = false;
      } else if (nudge && state.playing && Math.abs(drift) > (nudged ? SOFT_DRIFT / 3 : SOFT_DRIFT)) {
        setRate(node, rate * (drift < 0 ? 1 + SOFT_RATE : 1 - SOFT_RATE));
        nudged = true;
      } else {
        setRate(node, rate);
        nudged = false;
      }
    }
    if (state.playing && node.paused && !node.ended) {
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

  // Lo publicado debe coincidir con lo que pasa de verdad en la pantalla del host.
  const check = () => {
    const node = getVideo();
    if (!node || quiet() || node.readyState < 1) return;
    const now = Date.now();
    if (node.paused || node.currentTime !== moved.time) moved = { at: now, time: node.currentTime };
    const playing = !node.paused && !node.ended && now - moved.at < STALL;
    // Sin nada que contar todavía (recién abierta la ficha): no se anuncia una pausa en 0.
    if (!sent && !playing && node.currentTime < 1) return;
    if (
      !sent || sent.playing !== playing || sent.item !== item || rateOf(node) !== sent.rate
      || Math.abs(node.currentTime - projected()) > HOST_SEEK_MIN
      || (playing && now - sent.at >= HEARTBEAT)
    ) emit(playing, node);
  };

  const tick = () => {
    bind();
    if (host) check();
    else enforce();
  };

  /** El host pasó a otro capítulo: se va con él. Quien se adelantó solo espera al siguiente aviso. */
  const followEpisode = before => {
    if (host || !follow || !state?.item || state.item === before) return;
    const next = otherEpisode(state.item, item);
    if (next) onEpisode?.(next);
  };

  const setHost = next => {
    const was = host;
    host = Boolean(next);
    if (!host || was) return;
    calm();
    // Recibe el mando: lo que se publique ahora es lo que hay en su pantalla.
    sent = null;
    unbind();
    bind();
    check();
  };

  return {
    start(initial, isHost) {
      const before = state?.item;
      state = withSkew(initial) || null;
      bind();
      window.clearInterval(timer);
      timer = window.setInterval(tick, 1000);
      // Al recuperar la conexión el servidor pudo perder lo publicado.
      sent = null;
      host = false;
      setHost(isHost);
      // Volvió quien manda y aún no le da play: la sala lo espera donde va.
      if (host && !sent && state?.playing) {
        send?.({ t: 'playback', action: 'pause', position: targetPosition(state), rate: 1, item: state.item || item });
      }
      followEpisode(before);
      enforce();
    },
    setHost,
    /** Lo que tiene puesto esta pantalla (`itemKey`). */
    setItem(next) {
      // Mientras carga la lista de otra temporada no hay capítulo: aún no es un cambio.
      if (!next || next === item) return;
      const first = !item;
      item = next;
      if (first) return followEpisode();
      loading = true;
      // Los invitados se van al nuevo y esperan a que le cargue al host.
      if (host) emit(false, null);
    },
    setFollow(next) {
      follow = Boolean(next);
      lastSeekAt = 0;
      seeking = 0;
      if (!follow) return calm();
      followEpisode();
      enforce();
      return undefined;
    },
    apply(next) {
      if (!next) return;
      const before = state?.item;
      state = withSkew(next);
      muted = false;
      lastSeekAt = 0; // una orden nueva del host sí se obedece de inmediato
      onChange?.(state);
      followEpisode(before);
      enforce();
    },
    /** El invitado pidió permiso al navegador (clic en «Unirme»). */
    kick() {
      muted = false;
      lastSeekAt = 0;
      followEpisode();
      const node = getVideo();
      if (!node) return;
      if (!state || state.playing) node.play().catch(() => {});
      enforce();
    },
    stop() {
      window.clearInterval(timer);
      timer = 0;
      calm();
      unbind();
      state = null;
      host = false;
    },
  };
}
