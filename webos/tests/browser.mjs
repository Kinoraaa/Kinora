// Prueba la extensión de la app en un Chrome de escritorio contra la web real, mandando teclas como las del mando.
//
//   python webos/build.py --unpacked CARPETA
//   node webos/tests/browser.mjs RUTA_DE_CHROME CARPETA [captura.png]
//
// Hace falta «Chrome for Testing» o Chromium: el Chrome normal ya no admite --load-extension.
// No cubre lo propio del televisor: vídeo por hardware, teclado de LG, mando real ni rendimiento.
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const [chrome, folder, shot] = process.argv.slice(2);
const ID = 'ikkplgnegbekkbamfelhaeahnaddgnma';
const START = `chrome-extension://${ID}/kinora/start.html`;
// El navegador del televisor la pone con una función propia (chrome.privacy.network.siteUserAgent) que aquí no existe.
const settings = readFileSync(join(folder, 'settings.js'), 'utf8');
const UA = [...settings.match(/var TV_UA = ([\s\S]*?);\n/)[1].matchAll(/"([^"]*)"/g)].map(part => part[1]).join('');
const HLS = JSON.parse(readFileSync(new URL('../../package.json', import.meta.url), 'utf8')).dependencies['hls.js'];
const sleep = ms => new Promise(done => { setTimeout(done, ms); });

async function until(what, check, limit = 25000) {
  const end = Date.now() + limit;
  while (Date.now() < end) {
    const value = await check().catch(() => null);
    if (value) return value;
    await sleep(200);
  }
  throw new Error(`no ocurrió: ${what}`);
}

// --no-sandbox: como en el televisor, y para poder usar un Chrome descomprimido en cualquier carpeta.
async function launch(...extra) {
  const profile = mkdtempSync(join(tmpdir(), 'kinora-webos-'));
  const child = spawn(chrome, ['--headless=new', '--no-sandbox', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
    `--load-extension=${resolve(folder)}`, '--disable-features=DisableLoadExtensionCommandLineSwitch,Translate',
    '--no-first-run', '--kiosk', '--accept-lang=es,en', `--user-agent=${UA}`, '--enable-spatial-navigation',
    '--screen-info={1920x1080 devicePixelRatio=1.5}', '--force-device-scale-factor=1.5', '--deny-permission-prompts', ...extra, START], { stdio: 'ignore' });
  const exited = new Promise(done => { child.on('exit', done); });
  const port = await until('puerto', async () => readFileSync(join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]);
  const pages = async () => (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).filter(one => one.type === 'page');
  const attach = async page => {
    const socket = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((done, bad) => { socket.onopen = done; socket.onerror = bad; });
    const waiting = new Map();
    let last = 0;
    socket.onmessage = event => { const data = JSON.parse(event.data); waiting.get(data.id)?.(data); };
    const send = (method, params = {}) => new Promise(done => { waiting.set(++last, done); socket.send(JSON.stringify({ id: last, method, params })); });
    const run = async expression => {
      const answer = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      if (answer.result?.exceptionDetails) throw new Error(JSON.stringify(answer.result.exceptionDetails.exception));
      return answer.result?.result?.value;
    };
    const KEYS = { Escape: 27, Enter: 13, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39 };
    const press = async key => {
      const event = { key, code: key, windowsVirtualKeyCode: KEYS[key], ...(key === 'Enter' ? { text: '\r' } : {}) };
      await send('Input.dispatchKeyEvent', { type: 'keyDown', ...event });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', ...event, text: undefined });
      await sleep(350);
    };
    return { send, run, press };
  };
  const close = async () => { child.kill(); await exited; await sleep(300); rmSync(profile, { recursive: true, force: true, maxRetries: 5 }); };
  // Con la depuración abierta Chrome sigue vivo sin ventanas; en el televisor, sin ventanas termina la app.
  const closed = () => until('cerrar la ventana', async () => (await pages()).length === 0, 8000).then(() => true, () => false);
  return { pages, attach, closed, close };
}

let failed = 0;
function check(name, ok, detail = '') {
  if (!ok) failed += 1;
  console.log(`${ok ? 'OK   ' : 'FALLO'} ${name}${detail ? ` (${detail})` : ''}`);
}

async function online() {
  const app = await launch();
  try {
    const page = await until('abrir Kinora', async () => (await app.pages()).find(one => one.url.startsWith('https://kinora.com.co/')));
    check('la pantalla de arranque lleva a Kinora', true, page.url);
    const tv = await app.attach(page);
    await until('foco en un botón', () => tv.run(`document.activeElement !== document.body && document.activeElement.tagName`));
    const state = await tv.run(`({ lang: navigator.language, tv: document.documentElement.hasAttribute('data-tv-mode'),
      cookie: document.cookie.includes('kinora_tv=1'), signIn: Boolean(window.kinoraDesktop?.signIn),
      width: innerWidth, h264: MediaSource.isTypeSupported('video/mp4; codecs="avc1.640028,mp4a.40.2"'), history: history.length })`);
    check('idioma del televisor', state.lang === 'es', state.lang);
    check('modo TV activo', state.tv && state.cookie);
    check('inicio de sesión con QR', state.signIn);
    check('1280 píxeles de ancho, como en Android TV', state.width === 1280, String(state.width));
    check('H.264/AAC por MSE (lo que usa hls.js)', state.h264);

    const where = () => tv.run(`(() => { const r = document.activeElement.getBoundingClientRect(); return document.activeElement.tagName + Math.round(r.x) + ',' + Math.round(r.y + scrollY); })()`);
    const before = await where();
    await tv.press('ArrowDown');
    await tv.press('ArrowRight');
    check('las flechas mueven el foco', await where() !== before);

    check('el botón rojo no abre el menú del navegador', await tv.run(`!document.body.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))`));

    // El aviso de cookies: «Rechazar no esenciales» con las flechas y OK
    for (let i = 0; i < 4 && !/Rechazar/.test(await tv.run('document.activeElement.textContent')); i += 1) await tv.press('ArrowLeft');
    await tv.press('Enter');
    check('el aviso de cookies se contesta con el mando', await tv.run(`![...document.querySelectorAll('button')].some(n => /Rechazar no/.test(n.textContent))`));

    // Abrir una ficha con OK y volver con Atrás
    await tv.run(`document.querySelector('.stage__chip').focus()`);
    await tv.press('Enter');
    await until('abrir una ficha', () => tv.run(`location.pathname !== '/' && location.pathname`));
    check('OK abre una ficha', true, await tv.run('location.pathname'));
    await sleep(1500);
    await tv.press('Escape');
    await until('volver al inicio', () => tv.run(`location.pathname === '/'`));
    check('Atrás vuelve al inicio', true);

    // Campo de búsqueda: con OK a la primera (sin el «solo lectura» de Android)
    const field = await tv.run(`(() => { const f = [...document.querySelectorAll('input, textarea')].find(n => n.getClientRects().length); if (!f) return null;
      f.setAttribute('readonly', ''); f.setAttribute('data-tv-quiet', ''); f.focus(); const ok = !f.readOnly; f.blur(); return ok; })()`);
    if (field !== null) check('el buscador se puede escribir con un solo OK', field);

    if (shot) writeFileSync(shot, Buffer.from((await tv.send('Page.captureScreenshot')).result.data, 'base64'));

    // hls.js, la misma versión que Kinora, con un vídeo público de prueba y los filtros de la extensión puestos
    const video = await tv.run(`(async () => {
      await new Promise((done, bad) => { const s = document.createElement('script'); s.src = 'https://cdn.jsdelivr.net/npm/hls.js@${HLS}/dist/hls.min.js'; s.onload = done; s.onerror = bad; document.head.append(s); });
      const v = document.createElement('video'), h = new Hls(); v.muted = true; document.body.append(v);
      h.loadSource('https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8'); h.attachMedia(v); v.play().catch(() => {});
      for (let i = 0; i < 75 && v.currentTime < 1; i += 1) await new Promise(done => setTimeout(done, 200));
      const result = { time: v.currentTime, size: v.videoWidth + 'x' + v.videoHeight, levels: h.levels.length }; h.destroy(); v.remove(); return result; })()`);
    check('hls.js reproduce HLS', video.time >= 1, JSON.stringify(video));

    await tv.press('Escape');
    const first = await tv.run(`({ path: location.pathname, text: [...document.querySelectorAll('[role=status]')].map(n => n.textContent).join('|') })`);
    check('en el inicio, Atrás pregunta antes de salir', /otra vez para salir/.test(first.text) && first.path === '/', first.text);
    tv.press('Escape');
    check('el segundo Atrás cierra la app', await app.closed());
  } finally {
    await app.close();
  }
}

async function offline() {
  const app = await launch('--host-resolver-rules=MAP kinora.com.co ~NOTFOUND');
  try {
    const page = await until('pantalla sin conexión', async () => (await app.pages()).find(one => one.url.includes('?failed')));
    const tv = await app.attach(page);
    const text = await until('texto', () => tv.run(`document.activeElement.tagName === 'BUTTON' && document.querySelector('main').innerText`));
    check('sin conexión: pantalla propia con Reintentar enfocado', /No pudimos abrir Kinora/.test(text), text.replace(/\s+/g, ' '));
    tv.press('Escape');
    check('sin conexión: Atrás cierra la app', await app.closed());
  } finally {
    await app.close();
  }
}

for (const part of await Promise.allSettled([online(), offline()])) {
  if (part.status === 'rejected') check('prueba completa', false, part.reason.message);
}
process.exitCode = failed ? 1 : 0;
