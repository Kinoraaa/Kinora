import test from 'node:test';
import assert from 'node:assert/strict';

const disk = new Map();
globalThis.localStorage = {
  getItem: key => disk.get(key) ?? null, setItem: (key, value) => disk.set(key, String(value)), removeItem: key => disk.delete(key)
};
const { isSaved, loadSaved, saveAfterLogin, savedState, toggleSaved } = await import('../src/lib/savedList.js');

// Servidor de mentira: una lista por cuenta, lo último primero.
const accounts = { ana: [], luis: [] };
let who = 'ana';
let broken = false;
const same = (a, b) => a.media === b.media && a.id === b.id;
globalThis.fetch = async (_, options = {}) => {
  if (broken) return { ok: false };
  if (options.method !== 'POST') return { ok: true, json: async () => ({ ok: true, items: [...accounts[who]] }) };
  const { add, remove } = JSON.parse(options.body);
  if (remove) accounts[who] = accounts[who].filter(item => !same(item, remove));
  else accounts[who] = [...add.filter(item => !accounts[who].some(old => same(old, item))), ...accounts[who]];
  return { ok: true };
};
const ids = () => savedState().items.map(item => item.id);
const movie = id => ({ id, media: 'movie', title: `Título ${id}`, overview: 'no viaja' });

test('la lista que vivía en el navegador sube una vez y en el mismo orden', async () => {
  const old = Array.from({ length: 130 }, (_, i) => movie(i + 1));
  disk.set('kinora:mi-lista', JSON.stringify(old));
  accounts.ana = [movie(500)];
  broken = true;
  await loadSaved('ana');
  assert.equal(ids().length, 130); // se ve aunque no haya podido subir
  assert.ok(disk.has('kinora:mi-lista'));
  broken = false;
  await loadSaved('ana');
  assert.deepEqual(ids(), [...old.map(item => item.id), 500]);
  assert.equal(disk.has('kinora:mi-lista'), false);
  assert.equal(accounts.ana[0].overview, undefined);
});

test('guardar y quitar se ve al momento y queda en la cuenta', async () => {
  accounts.ana = [movie(1), movie(2), movie(3)];
  await loadSaved('ana');
  const saving = toggleSaved({ ...movie(9), media: 'tv' });
  assert.deepEqual(ids(), [9, 1, 2, 3]);
  assert.equal(isSaved(movie(9)), false); // la película 9 no es la serie 9
  assert.equal(await saving, true);
  assert.equal(await toggleSaved(movie(2)), true);
  assert.deepEqual(accounts.ana.map(item => item.id), [9, 1, 3]);
});

test('si la cuenta no lo guarda, vuelve a como estaba', async () => {
  broken = true;
  assert.equal(await toggleSaved(movie(1)), false);
  assert.equal(await toggleSaved(movie(77)), false);
  broken = false;
  assert.deepEqual(ids(), [9, 1, 3]);
});

test('cada cuenta ve la suya, y lo pedido sin sesión se guarda al entrar', async () => {
  await loadSaved('');
  assert.deepEqual(ids(), []);
  assert.equal(await toggleSaved(movie(4)), false);
  saveAfterLogin(movie(4));
  who = 'luis';
  await loadSaved('luis');
  await toggleSaved(movie(5));
  assert.deepEqual(accounts.luis.map(item => item.id), [5, 4]);
  assert.deepEqual(accounts.ana.map(item => item.id), [9, 1, 3]);
});
