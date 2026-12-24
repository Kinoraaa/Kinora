import test from 'node:test';
import assert from 'node:assert/strict';
import { engineRequest, engineStream, engineToken } from '../src/lib/engine.js';

const config = { port: 47615, token: 'a'.repeat(48) };
const json = (body, status = 200) => new Response(JSON.stringify(body), { status });

async function run(replies, params = { id: 7, media: 'movie', lang: 'es-MX' }) {
  const calls = [];
  const real = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), options });
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    return reply;
  };
  try {
    return { data: await engineStream(params, undefined, config), calls };
  } finally {
    globalThis.fetch = real;
  }
}

test('el motor responde con los datos que la página pidió a Kinora', async () => {
  const { data, calls } = await run([
    json({ ok: true, title: { title: 'Duna' } }),
    json({ ok: true, streams: [{ proxy_url: 'http://127.0.0.1:47615/api/cast?p=x&k=0' }], used: ['cuevana'] }),
  ]);
  assert.equal(data.alt_token, 'engine:cuevana');
  assert.equal(calls[1].url, 'http://127.0.0.1:47615/resolve');
  assert.deepEqual(JSON.parse(calls[1].options.body).meta, { title: 'Duna' });
});

test('sin motor, sin permiso parental o sin resultados sigue el servidor', async () => {
  const parental = await run([json({ error: 'parental' }, 403)]);
  assert.equal(parental.data, null);
  assert.equal(parental.calls.length, 1);
  assert.equal((await run([json({ title: {} }), new TypeError('apagado')])).data, null);
  assert.equal((await run([json({ title: {} }), json({ ok: false, error: 'not_found' })])).data, null);
  assert.equal(await engineStream({ id: 1 }, undefined, null), null);
  assert.equal((await run([], { id: 1, force_proxy: '1' })).calls.length, 0);
  // Lo que no se pudo reproducir pasa a la VM, y lo que ya va por la VM no vuelve.
  assert.equal((await run([], { id: 1, alt: engineToken(['a']), playback_failed: '1' })).calls.length, 0);
  assert.equal((await run([], { id: 1, alt: 'firmado.por.kinora' })).calls.length, 0);
});

test('cambiar de proveedor excluye los usados y renovar repite el último', () => {
  const base = { id: 7, media: 'tv', lang: 'es-MX', season: 1, episode: 2 };
  const next = engineRequest({ ...base, alt: engineToken(['a', 'b']) });
  assert.deepEqual([next.exclude, next.prefer, next.fresh], [['a', 'b'], undefined, false]);
  const renew = engineRequest({ ...base, renew: engineToken(['a', 'b']) });
  assert.deepEqual([renew.exclude, renew.prefer, renew.fresh], [['a'], 'b', true]);
});
