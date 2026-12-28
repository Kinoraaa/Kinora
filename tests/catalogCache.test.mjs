import test from 'node:test';
import assert from 'node:assert/strict';

// Un almacén como el del navegador, con lo justo que usa el módulo.
const stores = new Map();
globalThis.caches = {
  async open(name) {
    if (!stores.has(name)) stores.set(name, new Map());
    const map = stores.get(name);
    return {
      match: async key => map.get(key)?.clone(),
      put: async (key, response) => { map.delete(key); map.set(key, response); },
      keys: async () => [...map.keys()],
      delete: async key => map.delete(key)
    };
  }
};
const local = new Map();
globalThis.localStorage = {
  getItem: key => local.get(key) ?? null,
  setItem: (key, value) => local.set(key, String(value)),
  removeItem: key => local.delete(key)
};

const { cachedCatalog, setCatalogSafe, shelvesWithout, worthKeeping } = await import('../src/lib/catalogCache.js');

const settle = () => new Promise(resolve => setTimeout(resolve, 5));
const MINUTE = 60_000;
const source = (answers, safe = false) => {
  const calls = [];
  return {
    calls,
    load: async () => {
      calls.push(1);
      const next = answers[Math.min(calls.length, answers.length) - 1];
      if (next instanceof Error) throw next;
      return { data: next, safe };
    }
  };
};
const page = n => ({ items: [{ id: n }] });

test('una respuesta reciente no se vuelve a pedir; la vieja se enseña y se renueva por detrás', async t => {
  t.mock.timers.enable({ apis: ['Date'], now: 1_000_000 });
  const { load, calls } = source([page(1), page(2)]);
  const ask = () => cachedCatalog('/api/browse', '/api/browse?a=1', undefined, load);
  assert.deepEqual(await ask(), page(1));
  await settle();
  assert.deepEqual(await ask(), page(1));
  assert.equal(calls.length, 1);
  t.mock.timers.tick(31 * MINUTE);
  assert.deepEqual(await ask(), page(1));
  await settle();
  assert.equal(calls.length, 2);
  assert.deepEqual(await ask(), page(2));
  assert.equal(calls.length, 2);
});

test('una temporada vencida se pide de nuevo, y si el servidor falla vale la copia', async t => {
  t.mock.timers.enable({ apis: ['Date'], now: 1_000_000 });
  const season = n => ({ episodes: [{ number: n }] });
  const { load } = source([season(1), season(2), new Error('sin red')]);
  const ask = () => cachedCatalog('/api/season', '/api/season?id=9', undefined, load);
  await ask();
  await settle();
  t.mock.timers.tick(61 * MINUTE);
  assert.deepEqual(await ask(), season(2));
  await settle();
  t.mock.timers.tick(61 * MINUTE);
  assert.deepEqual(await ask(), season(2));
});

test('un 404 se respeta aunque haya copia', async t => {
  t.mock.timers.enable({ apis: ['Date'], now: 1_000_000 });
  const gone = Object.assign(new Error('no está'), { status: 404 });
  const { load } = source([{ id: 7 }, gone]);
  const ask = () => cachedCatalog('/api/detail', '/api/detail?id=7', undefined, load);
  await ask();
  await settle();
  t.mock.timers.tick(4 * 60 * MINUTE);
  await assert.rejects(ask, /no está/);
});

test('el modo seguro nunca ve lo guardado sin filtrar, ni al revés', async () => {
  const ask = load => cachedCatalog('/api/home', '/api/home?x=1', undefined, load);
  await ask(source([{ hero: [{ id: 'terror' }] }]).load);
  await settle();
  setCatalogSafe(true);
  const safe = { hero: [{ id: 'infantil' }] };
  assert.deepEqual(await ask(source([safe], true).load), safe);
  await settle();
  // Lo decide el servidor: una respuesta sin filtrar no entra en el cajón seguro.
  const url = '/api/home?x=2';
  await cachedCatalog('/api/home', url, undefined, source([{ hero: [{ id: 'terror' }] }], false).load);
  await settle();
  assert.deepEqual(await cachedCatalog('/api/home', url, undefined, source([safe], true).load), safe);
  setCatalogSafe(false);
  assert.deepEqual(await ask(source([safe]).load), { hero: [{ id: 'terror' }] });
});

test('no se guardan listas vacías, errores ni el aviso a los plugins', () => {
  assert.equal(worthKeeping({ genres: [] }), false);
  assert.equal(worthKeeping({ ok: false, error: 'x', items: [1] }), false);
  assert.equal(worthKeeping({ notice: true, items: [1] }), false);
  assert.equal(worthKeeping(null), false);
  assert.equal(worthKeeping({ id: 603 }), true);
});

test('lo guardado tiene un tope', async () => {
  for (let n = 0; n < 170; n += 1) {
    await cachedCatalog('/api/detail', `/api/detail?id=t${n}`, undefined, source([{ id: n + 1 }]).load);
  }
  await settle();
  assert.ok(stores.get('kinora-catalogo-1').size <= 160);
});

test('las filas compartidas quitan el título abierto y conservan su largo', () => {
  const items = Array.from({ length: 11 }, (_, id) => ({ id }));
  const [top] = shelvesWithout([{ key: 'top10', items }, { key: 'gems', items: [{ id: 3 }] }], '3');
  assert.equal(top.items.length, 10);
  assert.ok(top.items.every(item => item.id !== 3));
  assert.equal(shelvesWithout([{ key: 'gems', items: [{ id: 3 }] }], 3).length, 0);
});
