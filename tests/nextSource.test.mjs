import assert from 'node:assert/strict';
import test from 'node:test';
import { createNextSource } from '../src/lib/nextSource.js';
import { pairLevels, renewedUrl, swapHlsLink } from '../src/lib/linkRenewal.js';

test('el botón recoge la búsqueda que empezó al abrir el panel', async () => {
  let clock = 0;
  let calls = 0;
  const next = createNextSource(() => clock);
  const search = async () => ({ ok: true, n: ++calls });
  next.prepare('a', search);
  next.prepare('a', search);
  assert.deepEqual(await next.take('a', search), { ok: true, n: 1 });
  // Entregada una vez, la siguiente busca de nuevo.
  assert.equal((await next.take('a', search)).n, 2);
  // Otra fuente en pantalla, o pasado el permiso del enlace: no sirve lo anterior.
  next.prepare('a', search);
  assert.equal((await next.take('b', search)).n, 4);
  next.prepare('b', search);
  clock = 5 * 60_000;
  assert.equal((await next.take('b', search)).n, 6);
});

test('una búsqueda adelantada que falla no rompe el botón', async () => {
  const next = createNextSource();
  next.prepare('a', async () => { throw new Error('red'); });
  assert.equal(await next.take('a'), null);
  let signal;
  next.prepare('a', async value => { signal = value; return new Promise(() => {}); });
  await Promise.resolve();
  next.drop();
  assert.equal(signal.aborted, true);
});

test('el enlace renovado sigue por el mismo camino y calidad', () => {
  const entry = { type: 'hls', height: 1080, url: 'https://a.invalid/1?t=1', proxy_url: '/api/hls?p=1' };
  const fresh = [
    { type: 'hls', height: 720, url: 'https://a.invalid/2', proxy_url: '/p2' },
    { type: 'hls', height: 1080, url: 'https://a.invalid/1?t=2', proxy_url: '/p1' },
  ];
  assert.equal(renewedUrl(fresh, { entry, src: entry.url }), 'https://a.invalid/1?t=2');
  assert.equal(renewedUrl(fresh, { entry, src: entry.proxy_url }), '/p1');
  assert.equal(renewedUrl([{ type: 'mp4', url: 'https://a.invalid/x' }], { entry, src: entry.url }), null);
  assert.equal(renewedUrl(null, { entry, src: entry.url }), null);
});

const level = (height, uri, total) => ({ height, bitrate: height, uri, url: [uri], details: total ? { totalduration: total } : undefined });

function fakeHls(levels, total) {
  return class {
    static Events = { LEVEL_LOADED: 'loaded', ERROR: 'error' };
    handlers = {};
    levels = levels;
    on(name, run) { this.handlers[name] = run; }
    loadSource() {
      queueMicrotask(() => (total
        ? this.handlers.loaded('', { details: { totalduration: total } })
        : this.handlers.error('', { fatal: true, details: 'manifestLoadError' })));
    }
    destroy() {}
  };
}

test('solo cambia el enlace en marcha si es el mismo archivo', async () => {
  const fresh = [level(480, 'n480'), level(720, 'n720'), level(1080, 'n1080')];
  const playing = () => ({ levels: [level(720, 'v720', 600), level(1080, 'v1080')], userConfig: {}, audioTracks: [] });

  const good = playing();
  assert.equal(await swapHlsLink(fakeHls(fresh, 600.4), good, 'x'), true);
  assert.deepEqual(good.levels.map(row => [row.url[0], row.details]), [['n720', undefined], ['n1080', undefined]]);

  for (const Hls of [fakeHls(fresh, 540), fakeHls(fresh, 0), fakeHls([level(720, 'n720')], 600)]) {
    const kept = playing();
    assert.equal(await swapHlsLink(Hls, kept, 'x'), false);
    assert.equal(kept.levels[0].url[0], 'v720');
  }
  assert.equal(await swapHlsLink(fakeHls(fresh, 600), { ...playing(), audioTracks: [{}] }, 'x'), false);
  assert.equal(pairLevels([level(0, 'a')], [level(360, 'b')]).length, 1);
});
