// App de LG (webos/): no sale de Kinora y solo se actualiza con una ficha firmada.
import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = name => readFileSync(new URL(`../webos/app/kinora/${name}`, import.meta.url), 'utf8');
const { publicKey, privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
const SHA = 'a'.repeat(64);
const sheet = (about, key = privateKey) => {
  const datos = JSON.stringify({ tipo: 'webos', version: '1.0.1', archivo: 'Kinora-LG-1.0.1.ipk', sha256: SHA, ...about });
  return { datos, firma: sign('RSA-SHA256', Buffer.from(datos), key).toString('base64') };
};

function worker({ answer = sheet(), native = { ok: 1 }, version = '1.0.0', tabUrl = 'https://kinora.com.co/pelicula/603' } = {}) {
  const store = {};
  const calls = { native: [], updated: [], removed: [] };
  const on = {};
  const event = name => ({ addListener: listener => { on[name] = listener; } });
  const context = vm.createContext({
    URL, AbortSignal, TextEncoder, crypto, atob, console, setTimeout, Date,
    KINORA_KEY: publicKey.export({ format: 'jwk' }), importScripts() {},
    fetch: async () => ({ ok: true, json: async () => answer }),
    tvLoad: async () => ({ settings: {} }), applyUserAgent: async () => {},
    chrome: {
      runtime: {
        getURL: path => `chrome-extension://kinora/${path}`, getManifest: () => ({ version }), onMessage: event('message'),
        sendNativeMessage: async (host, message) => { calls.native.push([host, message]); return native; },
      },
      storage: { local: {
        get: async () => structuredClone(store), set: async data => { Object.assign(store, structuredClone(data)); },
        remove: async key => { delete store[key]; },
      } },
      tabs: {
        query: async () => [], get: async () => ({ url: tabUrl }),
        update: async (id, { url }) => { calls.updated.push([id, url]); }, remove: async id => { calls.removed.push(id); },
      },
      webNavigation: {
        onErrorOccurred: event('error'), onBeforeNavigate: event('before'), onCommitted: event('committed'),
        onCreatedNavigationTarget: event('created'),
      },
      windows: { getAll: async () => [], remove() {} },
    },
  });
  vm.runInContext(source('update.js'), context);
  vm.runInContext(source('background.js'), context);
  return { update: context.kinoraUpdate, store, calls, on };
}
const settle = () => new Promise(done => { setTimeout(done, 20); });

test('una ficha bien firmada y más nueva se guarda y se pide a Homebrew Channel', async () => {
  const { update, calls } = worker();
  assert.equal(await update.pending(), null);
  await update.check();
  assert.equal(await update.pending(), '1.0.1');
  assert.equal(await update.install(), true);
  const [[host, message]] = calls.native;
  assert.equal(host, 'co.com.kinora.update');
  assert.equal(JSON.stringify(message).length, 84);
  assert.equal(await update.pending(), null, 'un intento al día');
});

test('no se acepta otra firma, otra app, otro archivo ni una versión vieja', async () => {
  const stranger = generateKeyPairSync('rsa', { modulusLength: 2048 }).privateKey;
  for (const answer of [
    sheet({}, stranger), { ...sheet(), datos: sheet({ sha256: 'b'.repeat(64) }).datos }, sheet({ tipo: 'tv' }),
    sheet({ archivo: 'https://example.com/otro.ipk' }), sheet({ version: '1.0.0', archivo: 'Kinora-LG-1.0.0.ipk' }),
    sheet({ sha256: 'x' }),
  ]) {
    const { update } = worker({ answer });
    await update.check();
    assert.equal(await update.pending(), null, answer.datos);
  }
});

test('las versiones se comparan por número y no por texto', () => {
  const { update } = worker();
  assert.equal(update.newer('1.10.0', '1.9.9'), true);
  assert.equal(update.newer('1.9.9', '1.10.0'), false);
  assert.equal(update.newer('1.0.0', '1.0.0'), false);
});

test('sin Homebrew Channel lo dice y no insiste ese día', async () => {
  const { update } = worker({ native: { ok: 0 } });
  await update.check();
  assert.equal(await update.install(), false);
  assert.equal(await update.pending(), null);
});

test('la pantalla de arranque recibe la versión pendiente', async () => {
  const { on, store } = worker();
  store.kinoraUpdate = { version: '1.0.1', sha256: SHA };
  const reply = await new Promise(done => { assert.equal(on.message({ kinora: 'ready' }, {}, done), true); });
  assert.equal(reply.update, '1.0.1');
});

test('una web ajena no se queda con la pantalla', async () => {
  const { on, calls } = worker();
  on.before({ tabId: 1, frameId: 0, url: 'https://anuncio.example/' });
  on.before({ tabId: 2, frameId: 0, url: 'https://www.kinora.com.co/series?a=1' });
  on.before({ tabId: 3, frameId: 7, url: 'https://anuncio.example/' });
  on.before({ tabId: 4, frameId: 0, url: 'https://kinora.com.co/series' });
  on.before({ tabId: 5, frameId: 0, url: 'https://kinora.com.co.example.com/' });
  on.before({ tabId: 6, frameId: 0, url: 'chrome-extension://kinora/kinora/start.html' });
  await settle();
  assert.deepEqual(calls.updated.sort((a, b) => a[0] - b[0]), [
    [1, 'https://kinora.com.co/pelicula/603'], [2, 'https://kinora.com.co/series?a=1'], [5, 'https://kinora.com.co/pelicula/603'],
  ]);
});

test('no se abren ventanas; un enlace propio sigue en la misma', async () => {
  const { on, calls } = worker();
  on.created({ tabId: 8, sourceTabId: 1, sourceFrameId: 0, url: 'https://anuncio.example/' });
  on.created({ tabId: 9, sourceTabId: 1, sourceFrameId: 0, url: 'https://kinora.com.co/legal' });
  await settle();
  assert.deepEqual(calls.removed, [8, 9]);
  assert.deepEqual(calls.updated, [[1, 'https://kinora.com.co/legal']]);
});

test('dentro de la página, salir de Kinora se cancela antes de empezar', () => {
  const on = {};
  const page = { navigation: { addEventListener: (name, listener) => { on[name] = listener; } } };
  vm.runInContext(source('page.js'), vm.createContext({
    window: page, URL, addEventListener() {}, localStorage: { setItem() {} }, location: { origin: 'https://kinora.com.co' },
  }));
  const stopped = url => {
    let prevented = false;
    on.navigate({ cancelable: true, destination: { url }, preventDefault: () => { prevented = true; } });
    return prevented;
  };
  assert.equal(stopped('https://anuncio.example/'), true);
  assert.equal(stopped('https://kinora.com.co/series'), false);
});
