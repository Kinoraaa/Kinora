/**
 * El celular como control del televisor (streams/tv_remote.py). La TV guarda una clave propia y
 * un secreto que solo viaja en el QR, detrás de «#»: ni siquiera el servidor lo recibe hasta que
 * el celular manda la primera tecla, y de él solo guarda la huella.
 */
export const TV_REMOTE_OPEN = 'kinora:tv-remote';
const TV_KEY = 'kinora:tv-control';
const PHONE_KEY = 'kinora:control';
// Sin nadie usando el celular la TV solo pregunta de vez en cuando, para no ocupar al servidor.
const PHONE_ACTIVE = 300;
const IDLE_WAIT = 12_000;

const hex = bytes => Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
const random = size => hex(crypto.getRandomValues(new Uint8Array(size)));
const sha256 = async text => hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))));
const pause = (time, signal) => new Promise(resolve => {
  const timer = setTimeout(resolve, time);
  signal?.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
});

function read(key) {
  try {
    return JSON.parse(window.localStorage.getItem(key)) || null;
  } catch {
    return null;
  }
}

function write(key, value) {
  try {
    if (value) window.localStorage.setItem(key, JSON.stringify(value));
    else window.localStorage.removeItem(key);
  } catch { /* sin almacenamiento el vínculo dura lo que la página */ }
}

const post = (path, body) => fetch(path, {
  method: 'POST', credentials: 'same-origin', cache: 'no-store', referrerPolicy: 'same-origin',
  headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
});

export const openTvRemote = () => window.dispatchEvent(new Event(TV_REMOTE_OPEN));

// ── En el televisor ──────────────────────────────────────────────────────────

const NATIVE = new Set(['up', 'down', 'left', 'right', 'ok', 'back', 'volup', 'voldown', 'mute']);
const WEB_KEYS = {
  up: 'ArrowUp', down: 'ArrowDown', left: 'ArrowLeft', right: 'ArrowRight', ok: 'OK', back: 'GoBack',
  playpause: 'MediaPlayPause', rewind: 'MediaRewind', forward: 'MediaFastForward',
  volup: 'AudioVolumeUp', voldown: 'AudioVolumeDown', mute: 'AudioVolumeMute', chup: 'ChannelUp', chdown: 'ChannelDown'
};

/** Una tecla del celular hace lo mismo que la del control: en la app, incluso el volumen de la TV. */
export function pressOnTv(key) {
  if (NATIVE.has(key) && window.kinoraTv) window.kinoraTv.press(key);
  else if (WEB_KEYS[key]) {
    (document.activeElement || document.body).dispatchEvent(
      new KeyboardEvent('keydown', { key: WEB_KEYS[key], bubbles: true, cancelable: true }));
  }
}

const watching = () => {
  const title = document.title.replace(/\s*[—|·-]\s*Kinora.*$/, '');
  return {
    title: /^Kinora\b/.test(title) ? '' : title,
    playing: Array.from(document.querySelectorAll('video')).some(video => !video.paused && !video.muted)
  };
};

/**
 * Escucha al celular mientras el televisor esté encendido en Kinora. `onKey(tecla, texto)` recibe
 * cada pulsación y `onPhone(conectado)` avisa cuando aparece o se va.
 */
export function createTvLink({ onKey, onPhone }) {
  let pair = read(TV_KEY);
  if (!/^[0-9a-f]{64}$/.test(pair?.key) || !/^[0-9a-f]{32}$/.test(pair?.secret)) pair = null;
  let after = 0;
  let turn = 0;
  let running = true;
  let open = false;
  let phone = null;

  const save = next => {
    pair = next;
    write(TV_KEY, pair);
  };
  const setPhone = seconds => {
    phone = seconds;
    onPhone(seconds !== null && seconds !== undefined && seconds < 60);
    if (seconds !== null && !pair.linked) save({ ...pair, linked: true });
  };

  async function listen() {
    const mine = ++turn;
    let failures = 0;
    while (running && mine === turn && pair && (open || pair.linked) && !document.hidden) {
      const used = pair;
      const hold = open || (phone !== null && phone < PHONE_ACTIVE);
      let data = null;
      try {
        const response = await post('/api/remote/tv', {
          key: used.key, secret_hash: await sha256(used.secret), after, wait: hold, ...watching()
        });
        data = response.ok ? await response.json() : null;
      } catch { /* sin conexión: se intenta otra vez */ }
      if (!running || used.secret !== pair?.secret) return;
      if (data?.ok) {
        failures = 0;
        after = data.after;
        for (const item of data.keys) {
          if (item.key === 'bye') {
            unlink();
            return;
          }
          onKey(item.key, item.text);
        }
        // Otra petición de este televisor ocupó el lugar de esta.
        if (data.replaced) return;
        setPhone(data.phone);
        if (!hold && !(data.phone !== null && data.phone < PHONE_ACTIVE)) await pause(IDLE_WAIT);
      } else await pause(Math.min(30_000, 2000 * 2 ** failures++));
    }
  }

  function unlink() {
    // Con otro secreto, el celular de antes ve que ya no está vinculado.
    save({ key: pair.key, secret: random(16), linked: false });
    phone = null;
    onPhone(false);
    if (open) show();
  }

  /** Dirección que va en el QR. */
  function show() {
    open = true;
    if (!pair) save({ key: random(32), secret: random(16), linked: false });
    listen();
    return sha256(pair.key).then(id => `${window.location.origin}/control#${id.slice(0, 32)}.${pair.secret}`);
  }

  // Cuando cambia la pantalla o empieza un video, el celular se entera enseguida.
  let timer = 0;
  const refresh = () => {
    clearTimeout(timer);
    timer = setTimeout(() => { if (pair && (open || pair.linked)) listen(); }, 400);
  };
  const events = ['play', 'pause'];
  events.forEach(type => document.addEventListener(type, refresh, true));
  document.addEventListener('visibilitychange', refresh);
  const titles = new MutationObserver(refresh);
  titles.observe(document.head, { childList: true, subtree: true, characterData: true });
  listen();

  return {
    show,
    hide() { open = false; },
    unlink,
    stop() {
      running = false;
      clearTimeout(timer);
      titles.disconnect();
      events.forEach(type => document.removeEventListener(type, refresh, true));
      document.removeEventListener('visibilitychange', refresh);
    }
  };
}

// ── En el celular ────────────────────────────────────────────────────────────

/** El vínculo del QR que se acaba de abrir, o el de la última vez. */
export function phonePair() {
  const match = /^#([0-9a-f]{32})\.([0-9a-f]{32})$/.exec(window.location.hash);
  if (!match) return read(PHONE_KEY);
  const pair = { id: match[1], secret: match[2] };
  write(PHONE_KEY, pair);
  // El secreto no se queda en la barra de direcciones ni en el historial.
  window.history.replaceState(null, '', window.location.pathname);
  return pair;
}

export const forgetPhonePair = () => write(PHONE_KEY, null);

/** Manda teclas en orden y de una en una petición; `onState` recibe cómo está la TV. */
export function createPhoneLink(pair, onState) {
  let queue = [];
  let sending = false;
  let stopped = false;

  async function flush() {
    if (sending || stopped) return;
    sending = true;
    do {
      const keys = queue.splice(0, 10);
      let state = { status: 'offline' };
      try {
        const response = await post('/api/remote/send', { ...pair, keys });
        const data = await response.json();
        if (data.ok) state = { status: 'online', title: data.title, playing: data.playing };
        else if (data.error === 'unlinked') state = { status: 'unlinked' };
      } catch { /* sin conexión */ }
      if (state.status !== 'online') queue = [];
      if (!stopped) onState(state);
    } while (queue.length && !stopped);
    sending = false;
  }

  const timer = setInterval(() => { if (!document.hidden) flush(); }, 5000);
  const wake = () => { if (!document.hidden) flush(); };
  document.addEventListener('visibilitychange', wake);
  flush();
  return {
    press(key, text) {
      if (queue.length < 20) queue.push(text ? { key, text } : { key });
      flush();
    },
    stop() {
      stopped = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', wake);
    }
  };
}
