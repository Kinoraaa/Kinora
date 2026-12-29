import test from 'node:test';
import assert from 'node:assert/strict';

const { favoriteAfterLogin, favoriteState, loadFavorites, setFavorite, withFavorite } = await import('../src/lib/tvFavorites.js');

// Servidor de mentira: guarda los ids y puede fallar o tardar.
const account = { saved: [], broken: false, wait: 0, reads: 0 };
globalThis.fetch = async (_, options = {}) => {
  const answer = { saved: [...account.saved], broken: account.broken };
  await new Promise(resolve => setTimeout(resolve, account.wait));
  if (options.method !== 'POST') {
    account.reads += 1;
    return { ok: true, json: async () => ({ channels: answer.saved.map(id => ({ id })) }) };
  }
  if (answer.broken) return { ok: false };
  const { channel, on } = JSON.parse(options.body);
  account.saved = account.saved.filter(id => id !== channel).concat(on ? channel : []);
  return { ok: true };
};
const ids = () => favoriteState().channels.map(channel => channel.id);
// Espera a que se cumpla, no un tiempo fijo: con el equipo ocupado los 40 ms no alcanzaban.
const reach = async (read, expected) => {
  const limit = Date.now() + 5000;
  while (JSON.stringify(read()) !== JSON.stringify(expected) && Date.now() < limit) {
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  assert.deepEqual(read(), expected);
};
const settled = () => [ids(), favoriteState().ready, account.saved];

test('poner y quitar no repite canales', () => {
  const one = withFavorite([], { id: 'a' }, true);
  assert.equal(withFavorite(one, { id: 'a' }, true), one);
  assert.deepEqual(withFavorite(one, { id: 'a' }, false), []);
});

test('sin sesión no se pide ni se guarda nada', async () => {
  await loadFavorites('');
  await setFavorite({ id: 'a' }, true);
  assert.equal(account.reads, 0);
  assert.deepEqual(ids(), []);
});

test('un corazón tocado mientras llega la lista no se pierde', async () => {
  account.saved = ['viejo'];
  account.wait = 5;
  loadFavorites('ana');
  setFavorite({ id: 'nuevo' }, true);
  assert.deepEqual(ids(), ['nuevo']);
  await reach(settled, [['viejo', 'nuevo'], true, ['viejo', 'nuevo']]);
});

test('toques seguidos dejan lo último que se pidió', async () => {
  setFavorite({ id: 'x' }, true);
  setFavorite({ id: 'x' }, false);
  setFavorite({ id: 'x' }, true);
  await setFavorite({ id: 'x' }, false);
  assert.deepEqual(settled(), [['viejo', 'nuevo'], true, ['viejo', 'nuevo']]);
});

test('si no se pudo guardar, vuelve a la lista real y avisa', async () => {
  account.broken = true;
  setFavorite({ id: 'viejo' }, false);
  assert.deepEqual(ids(), ['nuevo']);
  await reach(settled, [['viejo', 'nuevo'], true, ['viejo', 'nuevo']]);
  assert.equal(favoriteState().failed, true);
  account.broken = false;
});

test('el canal marcado sin sesión se guarda al entrar, sin perder los que ya había', async () => {
  await loadFavorites('');
  account.saved = ['de-ana'];
  await favoriteAfterLogin({ id: 'elegido' });
  assert.deepEqual(account.saved, ['de-ana']);
  loadFavorites('ana');
  await reach(settled, [['de-ana', 'elegido'], true, ['de-ana', 'elegido']]);
  await favoriteAfterLogin({ id: 'otro' });
  assert.deepEqual(account.saved, ['de-ana', 'elegido', 'otro']);
});

test('al cambiar de cuenta no quedan los canales de la anterior', async () => {
  account.saved = ['de-luis'];
  const loading = loadFavorites('luis');
  assert.deepEqual(ids(), []);
  await loading;
  assert.deepEqual(ids(), ['de-luis']);
});
