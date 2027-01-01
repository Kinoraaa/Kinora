// Chat de Kinora: sesión firmada, WebSocket y malla de voz WebRTC.
//
// El servidor solo mueve texto y señalización (unos KB). El audio va de
// navegador a navegador, así que la VM no reenvía medios y no gasta ancho de
// banda. El vídeo de la sala compartida lo sigue sirviendo el CDN de origen:
// cada espectador pide sus segmentos y aquí solo se comparte el reloj.

const TOKEN_KEY = 'kinora:chat-token';

/** Identidad con la que se abrió el chat (id del usuario, no el nombre). */
// Incluye nombre y foto: si la persona los cambia, el token guardado ya no sirve
// y el chat no sigue mostrando los datos viejos.
const identityOf = user =>
  [user?.id || user?.email || user?.name || '', user?.name || '', user?.avatar || ''].join('|');

const readToken = who => {
  try {
    const raw = sessionStorage.getItem(TOKEN_KEY);
    if (!raw) return '';
    const parsed = JSON.parse(raw);
    if (!parsed?.token || !parsed?.exp) return '';
    if (parsed.exp * 1000 < Date.now() + 30000) return '';
    // Un token de invitado guardado antes de iniciar sesión dejaba al host
    // como «Invitado»: si la identidad no es la misma, se pide otro.
    if (who && parsed.who !== who) return '';
    return parsed.token;
  } catch {
    return '';
  }
};

const saveToken = (payload, who) => {
  try {
    sessionStorage.setItem(
      TOKEN_KEY,
      JSON.stringify({ token: payload.token, exp: payload.exp, who })
    );
  } catch {
    /* almacenamiento bloqueado: el token vive en memoria */
  }
};

let memoryToken = '';
let memoryWho = '';

/** Pide (o reutiliza) el token de chat para el usuario logueado. */
export async function chatSession(user, { force = false } = {}) {
  if (!user?.name) throw new Error('login_required');
  const who = identityOf(user);
  if (!force && memoryWho === who) return memoryToken;
  if (memoryWho && memoryWho !== who) memoryToken = '';
  if (!force) {
    const cached = readToken(who);
    if (cached) {
      memoryToken = cached;
      memoryWho = who;
      return cached;
    }
  }
  const res = await fetch('/api/chat/session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      id: who,
      name: user.name,
      avatar: user.avatar || '',
      provider: user.provider || ''
    })
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.ok || !data.token) throw new Error(data.error || 'session_failed');
  memoryToken = data.token;
  memoryWho = who;
  saveToken(data, who);
  return data.token;
}

export function resetChatSession() {
  memoryToken = '';
  memoryWho = '';
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

/** Crea el enlace de sala compartida (guarda el canal/título de origen). */
export async function createShare({ room, kind, ref, base }) {
  const res = await fetch('/api/chat/share', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ room, kind, ref, base })
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.ok || !data.code) throw new Error(data.error || 'share_failed');
  return data;
}

export class ChatSocket {
  constructor({ token, onEvent, onStatus, onFailed }) {
    this.token = token;
    this.onEvent = onEvent || (() => {});
    this.onStatus = onStatus || (() => {});
    this.onFailed = onFailed || (() => {});
    this.everOpened = false;
    this.ws = null;
    this.closed = false;
    this.retries = 0;
    this.pingTimer = 0;
    this.retryTimer = 0;
    this.lastPong = Date.now();
  }

  connect() {
    if (this.closed) return;
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const url = `${proto}://${window.location.host}/ws/chat`;
    this.onStatus('connecting');
    let ws;
    try {
      ws = new WebSocket(url);
    } catch {
      this.onStatus('offline');
      this.scheduleRetry();
      return;
    }
    this.ws = ws;

    ws.onopen = () => {
      ws.send(JSON.stringify({ t: 'auth', s: this.token }));
      this.retries = 0;
      this.everOpened = true;
      this.lastPong = Date.now();
      window.clearInterval(this.pingTimer);
      this.pingTimer = window.setInterval(() => {
        if (Date.now() - this.lastPong > 45000) {
          try {
            ws.close();
          } catch {
            /* ignore */
          }
          return;
        }
        this.send({ t: 'ping', ts: Date.now() });
      }, 20000);
      this.onStatus('online');
    };

    ws.onmessage = event => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!data || typeof data !== 'object') return;
      if (data.t === 'pong') {
        this.lastPong = Date.now();
        return;
      }
      if (data.t === 'ready') this.lastPong = Date.now();
      // Token vencido o revocado: reintentar con el mismo no sirve.
      if (data.t === 'error' && data.error === 'auth_required') this.closed = true;
      this.onEvent(data);
    };

    ws.onclose = () => {
      window.clearInterval(this.pingTimer);
      this.onStatus('offline');
      // Nunca abrió: el proxy no deja pasar el Upgrade. Se cambia a long-poll.
      if (!this.everOpened && !this.closed) {
        this.closed = true;
        this.onFailed();
        return;
      }
      this.scheduleRetry();
    };

    ws.onerror = () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    };
  }

  scheduleRetry() {
    if (this.closed) return;
    this.retries = Math.min(this.retries + 1, 5);
    const delay = Math.min(10000, 800 * 2 ** (this.retries - 1));
    window.clearTimeout(this.retryTimer);
    this.retryTimer = window.setTimeout(() => this.connect(), delay);
  }

  send(payload) {
    const ws = this.ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    try {
      ws.send(JSON.stringify(payload));
      return true;
    } catch {
      return false;
    }
  }

  close() {
    this.closed = true;
    window.clearInterval(this.pingTimer);
    window.clearTimeout(this.retryTimer);
    try {
      this.ws?.close();
    } catch {
      /* ignore */
    }
    this.ws = null;
  }
}

const STUN_ONLY = {
  iceServers: [{ urls: ['stun:stun.l.google.com:19302', 'stun:stun1.l.google.com:19302'] }],
  relay: false
};
const RELAY_STORAGE = 'kinora:chat-relay';
let iceCache = null;

/** STUN + TURN del servidor (credenciales temporales); sin TURN queda solo STUN. */
export async function loadIce() {
  if (iceCache && iceCache.exp > Date.now()) return iceCache.value;
  let value = STUN_ONLY;
  try {
    const res = await fetch('/api/chat/ice', { cache: 'no-store', credentials: 'same-origin' });
    const data = await res.json();
    if (res.ok && Array.isArray(data.iceServers) && data.iceServers.length) {
      value = { iceServers: data.iceServers, relay: Boolean(data.relay) };
    }
    iceCache = { value, exp: Date.now() + Math.max(60, Number(data.ttl || 0) / 2) * 1000 };
  } catch {
    iceCache = { value, exp: Date.now() + 60000 };
  }
  return value;
}

/** «Ocultar mi IP»: toda la voz pasa por el TURN y nadie ve tu IP real. */
export function hideIpEnabled() {
  try {
    return localStorage.getItem(RELAY_STORAGE) === '1';
  } catch {
    return false;
  }
}

export function setHideIp(on) {
  try {
    localStorage.setItem(RELAY_STORAGE, on ? '1' : '0');
  } catch {
    /* ignore */
  }
}

const MIC_AUDIO = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };

const MIC_STORAGE = 'kinora:chat-mic';

/** Id del micrófono elegido a mano (vacío = el predeterminado del sistema). */
export function savedMicId() {
  try {
    return localStorage.getItem(MIC_STORAGE) || '';
  } catch {
    return '';
  }
}

export function saveMicId(deviceId) {
  try {
    if (deviceId) localStorage.setItem(MIC_STORAGE, deviceId);
    else localStorage.removeItem(MIC_STORAGE);
  } catch {
    /* almacenamiento bloqueado */
  }
}

/** ¿El navegador puede pedir micrófono en esta página? */
export function micSupport() {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return typeof window !== 'undefined' && window.isSecureContext === false ? 'insecure' : 'unsupported';
  }
  return '';
}

/** Motivo concreto del fallo, para poder explicarlo en vez de callarse. */
export function micErrorCode(error) {
  const name = String(error?.name || '');
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'mic_denied';
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'mic_notfound';
  if (name === 'NotReadableError' || name === 'AbortError') return 'mic_busy';
  return 'mic_failed';
}

/**
 * Micrófonos disponibles. Las etiquetas solo llegan después del permiso; por
 * eso la lista se pide también cuando el usuario ya está dentro de la sala.
 */
export async function listMics() {
  if (!navigator.mediaDevices?.enumerateDevices) return [];
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices
      .filter(device => device.kind === 'audioinput')
      .map((device, index) => ({
        id: device.deviceId || `mic-${index}`,
        label: device.label || `Micrófono ${index + 1}`
      }));
  } catch {
    return [];
  }
}

/**
 * Malla de voz para hasta 7 personas (6 conexiones por cabeza).
 * Quien entra crea las ofertas; los que ya estaban responden. Con ese orden no
 * hay "glare" y no hace falta negociación perfecta.
 */
export class VoiceMesh {
  constructor({ send, onPeers, onLevel, onSelfLevel, onError, onMic }) {
    this.send = send || (() => {});
    this.onPeers = onPeers || (() => {});
    this.onLevel = onLevel || (() => {});
    this.onSelfLevel = onSelfLevel || (() => {});
    this.onError = onError || (() => {});
    this.onMic = onMic || (() => {}); // el micrófono se abrió después de entrar
    this.selfAnalyser = null;
    this.micError = '';
    this.deviceId = '';
    this.local = null;
    this.peers = new Map();
    this.audio = new Map();
    this.analysers = new Map();
    this.levels = new Map();
    this.levelTimer = 0;
    this.muted = false;
    this.active = false;
    this.pending = new Map();
  }

  /** Espera a que ICE termine: así la señalización cabe en un solo mensaje. */
  waitIce(pc) {
    if (!pc || pc.iceGatheringState === 'complete') return Promise.resolve();
    return new Promise(resolve => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        pc.removeEventListener('icegatheringstatechange', check);
        resolve();
      };
      const check = () => {
        if (pc.iceGatheringState === 'complete') finish();
      };
      pc.addEventListener('icegatheringstatechange', check);
      window.setTimeout(finish, 2500);
    });
  }

  /** Pide el micrófono y deja el motivo exacto del fallo en `micError`. */
  async acquireMic(deviceId = this.deviceId) {
    const unsupported = micSupport();
    if (unsupported) {
      this.micError = unsupported;
      return null;
    }
    const audio = { ...MIC_AUDIO };
    if (deviceId) audio.deviceId = { exact: deviceId };
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio, video: false });
      this.micError = '';
      return stream;
    } catch (error) {
      this.micError = micErrorCode(error);
      return null;
    }
  }

  /** Devuelve la pista nueva a cada conexión (sin renegociar si ya había). */
  attachLocal(stream) {
    this.setSelfAnalyser(stream);
    const track = stream.getAudioTracks()[0];
    if (!track) return;
    if (this.muted) track.enabled = false;
    this.peers.forEach((pc, id) => {
      const sender = pc.getSenders().find(item => item.track?.kind === 'audio');
      if (sender) {
        sender.replaceTrack(track).catch(() => {});
      } else {
        try {
          pc.addTrack(track, stream);
        } catch {
          /* conexión ya cerrada */
        }
        this.renegotiate(id).catch(() => {});
      }
    });
  }

  /** El medidor propio: así se ve que el micro capta antes de culpar a la sala. */
  setSelfAnalyser(stream) {
    if (this.selfAnalyser) {
      this.selfAnalyser.ctx.close().catch(() => {});
      this.selfAnalyser = null;
    }
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      ctx.resume?.().catch(() => {});
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      this.selfAnalyser = { ctx, analyser, buffer: new Uint8Array(analyser.fftSize) };
    } catch {
      this.selfAnalyser = null;
    }
  }

  /**
   * Entra a la malla. Sin micrófono no se falla: se entra a escuchar, como en
   * Discord, pero el motivo se devuelve para poder ofrecer un reintento.
   */
  async start(peers = [], options = {}) {
    if (this.active) return { ok: true, listenOnly: !this.local, error: this.micError };
    if (typeof RTCPeerConnection === 'undefined') return { ok: false, error: 'unsupported' };
    this.active = true;
    this.listenOnly = false;
    this.deviceId = options.deviceId || this.deviceId || savedMicId();

    const blocked = micSupport();
    if (blocked) {
      this.listenOnly = true;
      this.micError = blocked;
      this.onError?.(blocked);
    } else {
      // Si el diálogo de permiso se queda sin responder no se puede bloquear
      // la entrada: a los 8 s se entra como oyente. Si el permiso llega más
      // tarde (móvil lento) el micro se adopta en caliente en vez de tirarlo.
      const request = this.acquireMic(this.deviceId);
      const timeout = new Promise(resolve => window.setTimeout(() => resolve(null), 8000));
      const used = await Promise.race([request, timeout]);
      if (used) {
        this.local = used;
        this.setMuted(this.muted); // quien vuelve a entrar en silencio sigue en silencio
        this.listenOnly = false;
        this.setSelfAnalyser(used);
      } else {
        this.local = null;
        this.listenOnly = true;
        this.onError?.(this.micError || 'mic_failed');
        request.then(late => {
          // Llegó fuera de plazo: si seguimos en la sala, se usa.
          if (late && this.active) {
            if (this.adoptStream(late)) this.onMic();
          }
          else late?.getTracks().forEach(track => track.stop());
        });
      }
    }

    this.levelTimer = window.setInterval(() => this.emitLevels(), 220);
    for (const peer of peers) await this.offer(peer);
    return { ok: true, listenOnly: this.listenOnly, error: this.micError };
  }

  /** Convierte a oyente en hablante cuando el permiso se concede después. */
  adoptStream(stream) {
    if (!stream) return false;
    if (this.local) {
      stream.getTracks().forEach(track => track.stop());
      return false;
    }
    this.local = stream;
    this.listenOnly = false;
    this.micError = '';
    this.attachLocal(stream);
    return true;
  }

  /** Botón "activar micrófono": reintenta el permiso sin salir de la sala. */
  async enableMic(deviceId = this.deviceId) {
    const stream = await this.acquireMic(deviceId);
    if (!stream) return { ok: false, error: this.micError || 'mic_failed' };
    if (this.adoptStream(stream)) return { ok: true };
    stream.getTracks().forEach(track => track.stop());
    return { ok: true };
  }

  /** Cambia de micrófono sin cortar la llamada. */
  async setDevice(deviceId) {
    const next = deviceId || '';
    this.deviceId = next;
    saveMicId(next);
    const stream = await this.acquireMic(next);
    if (!stream) return { ok: false, error: this.micError || 'mic_failed' };
    if (!this.active) {
      stream.getTracks().forEach(track => track.stop());
      return { ok: true };
    }
    const previous = this.local;
    this.local = stream;
    this.listenOnly = false;
    this.micError = '';
    this.attachLocal(stream);
    previous?.getTracks().forEach(track => track.stop());
    return { ok: true };
  }

  /** Reoferta a un par cuando hay que añadir una pista nueva. */
  async renegotiate(id) {
    const pc = this.peers.get(id);
    if (!pc || pc.signalingState === 'closed') return;
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await this.waitIce(pc);
    this.send({
      t: 'signal',
      to: id,
      data: { sdp: { type: offer.type, sdp: offer.sdp }, candidates: this.pending.get(id) || [] }
    });
  }

  emitLevels() {
    const out = {};
    this.analysers.forEach((data, id) => {
      data.analyser.getByteTimeDomainData(data.buffer);
      let sum = 0;
      for (let i = 0; i < data.buffer.length; i += 1) {
        const value = (data.buffer[i] - 128) / 128;
        sum += value * value;
      }
      const rms = Math.sqrt(sum / data.buffer.length);
      const level = Math.max(0, Math.min(1, rms * 4));
      const previous = this.levels.get(id) || 0;
      this.levels.set(id, level);
      if (Math.abs(level - previous) > 0.06) out[id] = level;
    });
    if (Object.keys(out).length) this.onLevel(out);

    if (this.selfAnalyser && !this.muted) {
      const { analyser, buffer } = this.selfAnalyser;
      analyser.getByteTimeDomainData(buffer);
      let sum = 0;
      for (let i = 0; i < buffer.length; i += 1) {
        const value = (buffer[i] - 128) / 128;
        sum += value * value;
      }
      this.onSelfLevel(Math.max(0, Math.min(1, Math.sqrt(sum / buffer.length) * 4)));
    } else if (this.selfAnalyser) {
      this.onSelfLevel(0);
    }
  }

  async createPeer(id) {
    if (this.peers.has(id)) return this.peers.get(id);
    const ice = await loadIce();
    const existing = this.peers.get(id);
    if (existing) return existing;
    const pc = new RTCPeerConnection({
      iceServers: ice.iceServers,
      iceTransportPolicy: ice.relay && hideIpEnabled() ? 'relay' : 'all'
    });
    this.peers.set(id, pc);

    if (this.local) {
      for (const track of this.local.getTracks()) pc.addTrack(track, this.local);
    } else {
      // Oyente sin micro: pide una pista de audio en recepción, si no la oferta
      // sale sin m-lines y no le llega voz de nadie.
      pc.addTransceiver('audio', { direction: 'recvonly' });
    }

    // Sin trickle: se acumulan los candidatos y viajan con la oferta/respuesta.
    // Con long-polling eso ahorra tres o cuatro idas y vueltas por peer.
    pc.onicecandidate = event => {
      if (!event.candidate) return;
      const list = this.pending.get(id) || [];
      list.push(event.candidate.toJSON());
      this.pending.set(id, list);
    };

    pc.ontrack = event => {
      const [stream] = event.streams;
      if (!stream) return;
      let element = this.audio.get(id);
      if (!element) {
        element = document.createElement('audio');
        element.autoplay = true;
        element.playsInline = true;
        element.setAttribute('playsinline', '');
        element.dataset.chatPeer = id;
        // `display:none` deja el audio mudo en algunos navegadores móviles:
        // mejor sacarlo de la vista sin quitarlo del árbol.
        element.style.position = 'absolute';
        element.style.left = '-9999px';
        element.style.width = '1px';
        element.style.height = '1px';
        element.style.opacity = '0';
        element.style.pointerEvents = 'none';
        document.body.appendChild(element);
        this.audio.set(id, element);
      }
      element.srcObject = stream;
      // iOS y Chrome móvil bloquean la reproducción sin gesto: se reintenta
      // con el primer toque, que es lo que hace el usuario al entrar.
      element.play?.().catch(() => {
        const resume = () => element.play?.().catch(() => {});
        window.addEventListener('click', resume, { once: true });
        window.addEventListener('touchstart', resume, { once: true });
      });

      try {
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        ctx.resume?.().catch(() => {});
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 512;
        source.connect(analyser);
        this.analysers.set(id, { ctx, analyser, buffer: new Uint8Array(analyser.fftSize) });
      } catch {
        /* el medidor es opcional */
      }
    };

    pc.onconnectionstatechange = () => {
      const state = pc.connectionState;
      if (state === 'failed') {
        // Sin TURN una red móvil puede no encontrar pareja: el usuario tiene
        // que saber que no es su micrófono sino la conexión.
        this.onError?.('peer_failed');
        this.dropPeer(id);
      }
      if (state === 'closed') this.dropPeer(id);
    };

    return pc;
  }

  async offer(peer) {
    const pc = await this.createPeer(peer.id);
    try {
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await this.waitIce(pc);
      this.send({
        t: 'signal',
        to: peer.id,
        data: {
          sdp: { type: offer.type, sdp: offer.sdp },
          candidates: this.pending.get(peer.id) || [],
          name: peer.name || ''
        }
      });
    } catch (err) {
      this.onError?.('peer_failed');
    }
  }

  /**
   * Los candidatos solo valen DESPUÉS de tener la descripción remota. Antes,
   * Chrome los rechaza y, como no hay trickle, se perdían todos: ICE no
   * encontraba pareja y la llamada se quedaba muda aunque la señalización
   * respondiera 200.
   */
  async addRemoteCandidates(pc, list) {
    if (!Array.isArray(list)) return;
    for (const candidate of list) {
      try {
        await pc.addIceCandidate(candidate);
      } catch {
        /* candidato repetido o fuera de orden */
      }
    }
  }

  async handleSignal(from, data) {
    if (!from || !data) return;
    let pc;
    try {
      pc = await this.createPeer(from);
    } catch {
      this.onError?.('peer_failed');
      return;
    }

    if (data.sdp?.type === 'offer') {
      try {
        await pc.setRemoteDescription({ type: 'offer', sdp: data.sdp.sdp });
      } catch {
        return;
      }
      await this.addRemoteCandidates(pc, data.candidates);
      try {
        const answer = await pc.createAnswer();
        await pc.setLocalDescription(answer);
        await this.waitIce(pc);
        this.send({
          t: 'signal',
          to: from,
          data: {
            sdp: { type: answer.type, sdp: answer.sdp },
            candidates: this.pending.get(from) || []
          }
        });
      } catch {
        this.onError?.('peer_failed');
      }
      return;
    }

    if (data.sdp?.type === 'answer') {
      try {
        if (pc.signalingState === 'have-local-offer') {
          await pc.setRemoteDescription({ type: 'answer', sdp: data.sdp.sdp });
        }
      } catch {
        return;
      }
      await this.addRemoteCandidates(pc, data.candidates);
    }
  }

  setMuted(muted) {
    this.muted = Boolean(muted);
    this.local?.getAudioTracks().forEach(track => {
      track.enabled = !this.muted;
    });
  }

  /** Cierra las conexiones de quien ya salió, sin esperar a que la red lo note. */
  keep(members) {
    const inside = new Set(members.map(member => member.id));
    for (const id of [...this.peers.keys()]) if (!inside.has(id)) this.dropPeer(id);
  }

  dropPeer(id) {
    const pc = this.peers.get(id);
    if (pc) {
      pc.onicecandidate = null;
      pc.ontrack = null;
      try {
        pc.close();
      } catch {
        /* ignore */
      }
      this.peers.delete(id);
    }
    const element = this.audio.get(id);
    if (element) {
      element.srcObject = null;
      element.remove();
      this.audio.delete(id);
    }
    const analyser = this.analysers.get(id);
    if (analyser) {
      analyser.ctx.close().catch(() => {});
      this.analysers.delete(id);
    }
    this.onPeers?.([...this.peers.keys()]);
  }

  stop() {
    window.clearInterval(this.levelTimer);
    for (const id of [...this.peers.keys()]) this.dropPeer(id);
    this.local?.getTracks().forEach(track => track.stop());
    this.local = null;
    if (this.selfAnalyser) {
      this.selfAnalyser.ctx.close().catch(() => {});
      this.selfAnalyser = null;
    }
    this.muted = false;
    this.active = false;
    this.listenOnly = false;
    this.micError = '';
    this.pending.clear();
  }
}

const sleep = ms => new Promise(resolve => window.setTimeout(resolve, ms));

/**
 * Transporte por long-polling.
 *
 * Existe porque muchos proxies (nginx sin `Upgrade`, túneles, paneles) cortan
 * el WebSocket antes de empezar. La API es la misma que la del socket: el
 * servidor mantiene la petición abierta hasta 20 s y devuelve los eventos en
 * cuanto ocurren, así que la latencia sigue siendo baja y no hay sondeo loco.
 */
export class ChatPoll {
  constructor({ token, room = '', code = '', watch = true, own = '', onEvent, onStatus }) {
    this.token = token;
    this.watch = watch;
    this.own = own;
    this.onEvent = onEvent || (() => {});
    this.onStatus = onStatus || (() => {});
    this.closed = false;
    // La sala se conoce desde el arranque: sin WebSocket no hay `ready` que
    // dispare el join, así que la primera petición ya la lleva.
    this.room = room;
    this.code = code;
    this.joined = false;
    this.sid = '';
    try {
      this.sid = sessionStorage.getItem('kinora:chat-sid') || '';
      if (!this.sid) {
        this.sid = Math.random().toString(36).slice(2, 10);
        sessionStorage.setItem('kinora:chat-sid', this.sid);
      }
    } catch {
      this.sid = String(Date.now());
    }
  }

  connect() {
    this.onStatus('connecting');
    this.onHide = () => this.leave();
    window.addEventListener('pagehide', this.onHide);
    this.loop();
  }

  leave() {
    if (!this.joined || !this.token) return;
    this.joined = false;
    const body = JSON.stringify({ s: this.token, sid: this.sid });
    try {
      if (navigator.sendBeacon?.('/api/chat/leave', new Blob([body], { type: 'application/json' }))) return;
    } catch {
      /* sin beacon se usa fetch */
    }
    fetch('/api/chat/leave', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body,
      keepalive: true
    }).catch(() => {});
  }

  async loop() {
    // Errores seguidos (sala llena, límite, red caída): la espera crece hasta
    // 30 s. Con 1,5 s fijos una pestaña olvidada martillaba el servidor.
    let failures = 0;
    while (!this.closed) {
      if (!this.room) {
        await sleep(150);
        continue;
      }
      const params = new URLSearchParams({
        sid: this.sid,
        room: this.room,
        code: this.code,
        first: this.joined ? '0' : '1',
        wait: '20'
      });
      if (!this.watch) params.set('watch', '0');
      if (this.own && !this.joined) params.set('own', this.own);
      let events = [];
      try {
        const controller = new AbortController();
        const timer = window.setTimeout(() => controller.abort(), 26000);
        const res = await fetch(`/api/chat/poll?${params.toString()}`, {
          signal: controller.signal,
          cache: 'no-store',
          headers: { Accept: 'application/json', 'X-Chat-Session': this.token }
        });
        window.clearTimeout(timer);
        if (this.closed) return;
        if (res.status === 401) {
          this.onStatus('offline');
          this.onEvent({ t: 'error', error: 'auth' });
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) {
          throw Object.assign(new Error(data.error || 'poll'), {
            retryAfter: Number(res.headers.get('Retry-After')) || 0,
          });
        }
        failures = 0;
        events = data.events || [];
        if (events.some(event => event.t === 'joined')) this.joined = true;
        this.onStatus('online');
      } catch (error) {
        if (this.closed) return;
        this.onStatus('offline');
        failures = Math.min(failures + 1, 6);
        const backoff = Math.min(30000, 1500 * 2 ** (failures - 1));
        await sleep(Math.max(backoff, (error?.retryAfter || 0) * 1000));
        continue;
      }
      for (const event of events) this.onEvent(event);
      await sleep(events.length ? 80 : 120);
    }
  }

  send(payload) {
    const kind = payload?.t;
    if (kind === 'join') {
      const room = payload.room || '';
      if (room && room !== this.room) {
        this.room = room;
        this.code = payload.code || '';
        this.joined = false;
      }
      return true;
    }
    if (kind === 'ping') return true;
    if (kind === 'say') return this.post('/api/chat/send', { text: payload.text });
    if (kind === 'voice.create') return this.post('/api/chat/voice', { action: 'create', name: payload.name });
    if (kind === 'voice.join') return this.post('/api/chat/voice', { action: 'join', id: payload.id });
    if (kind === 'voice.leave') return this.post('/api/chat/voice', { action: 'leave' });
    if (kind === 'voice.state') return this.post('/api/chat/voice', { action: 'state', muted: Boolean(payload.muted) });
    if (kind === 'signal') return this.post('/api/chat/signal', { to: payload.to, data: payload.data }, false);
    if (kind === 'playback') {
      const { action, position, rate, item } = payload;
      return this.post('/api/chat/playback', { action, position, rate, item }, false);
    }
    return false;
  }

  async post(path, body, emit = true) {
    try {
      const res = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ s: this.token, sid: this.sid, room: this.room, watch: this.watch, own: this.own, ...body })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) {
        this.onEvent({ t: 'error', error: data.error || 'server' });
        return false;
      }
      if (data.m) this.onEvent({ t: 'msg', m: data.m });
      if (emit && data.event) this.onEvent(data.event);
      return true;
    } catch {
      this.onEvent({ t: 'error', error: 'server' });
      return false;
    }
  }

  close() {
    this.leave();
    if (this.onHide) window.removeEventListener('pagehide', this.onHide);
    this.closed = true;
    this.room = '';
  }
}

/**
 * Elige transporte: WebSocket si el proxy lo permite y, si el handshake muere,
 * long-polling para el resto de la sesión de la pestaña.
 */
export class ChatClient {
  /**
   * `watch: false` es quien entra solo a conversar: nunca recibe el mando del video.
   * `own` es la sesión que recibió quien creó la sala: con ella el servidor sabe de quién es.
   */
  constructor({ token, room = '', code = '', watch = true, own = '', onEvent, onStatus }) {
    this.own = own;
    this.token = token;
    this.room = room;
    this.code = code;
    this.watch = watch;
    this.onEvent = onEvent || (() => {});
    this.onStatus = onStatus || (() => {});
    this.mode = 'ws';
    this.transport = null;
    try {
      if (sessionStorage.getItem('kinora:chat-transport') === 'poll') this.mode = 'poll';
    } catch {
      /* almacenamiento bloqueado */
    }
  }

  connect() {
    if (this.mode === 'poll') return this.startPoll();
    this.transport = new ChatSocket({
      token: this.token,
      onEvent: this.onEvent,
      onStatus: this.onStatus,
      onFailed: () => {
        try {
          sessionStorage.setItem('kinora:chat-transport', 'poll');
        } catch {
          /* ignore */
        }
        this.mode = 'poll';
        this.startPoll();
      }
    });
    this.transport.connect();
    return undefined;
  }

  startPoll() {
    this.transport = new ChatPoll({
      token: this.token,
      room: this.room,
      code: this.code,
      watch: this.watch,
      own: this.own,
      onEvent: this.onEvent,
      onStatus: this.onStatus
    });
    this.transport.connect();
  }

  send(payload) {
    if (payload.t === 'join') payload = { ...payload, watch: this.watch, own: this.own };
    return this.transport ? this.transport.send(payload) : false;
  }

  /** Seguir el video de la sala o verlo por su cuenta. Se recuerda para cuando se reconecte. */
  setWatch(on) {
    this.watch = on;
    if (this.transport) this.transport.watch = on;
    this.send({ t: 'playback', action: on ? 'follow' : 'unfollow' });
  }

  close() {
    this.transport?.close();
    this.transport = null;
  }
}
