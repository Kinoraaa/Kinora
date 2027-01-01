import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';

const store = new Map();
let room = Infinity;
globalThis.localStorage = {
  get length() { return store.size; },
  key: index => [...store.keys()][index] ?? null,
  getItem: key => store.get(key) ?? null,
  removeItem: key => store.delete(key),
  setItem(key, value) {
    let used = value.length;
    for (const [other, text] of store) if (other !== key) used += text.length;
    if (used > room) throw new Error('QuotaExceededError');
    store.set(key, value);
  }
};
globalThis.window = { localStorage: globalThis.localStorage };

const history = await import('../src/lib/history.js');
const { setCachedSub, getCachedSub } = await import('../src/lib/subCache.js');
const { clearHistory, clearedAt, getProgress, lastAudioLang, listContinueWatching, listHistory, mergeHistory, resumePoint, saveProgress, setClockOffset } = history;

let clock = 1_700_000_000_000;
Date.now = () => (clock += 1000);
beforeEach(() => { store.clear(); room = Infinity; setClockOffset(0); });

const see = (episode, minute, extra = {}) => saveProgress('ana', {
  id: 7, media: 'tv', title: 'Serie', season: 1, episode, currentTime: minute * 60, duration: 40 * 60,
  next: { season: 1, episode: episode + 1, name: `Capítulo ${episode + 1}` }, ...extra
});
const resume = () => listContinueWatching('ana').map(entry => [entry.id, entry.season, entry.episode, entry.currentTime / 60]);

test('«Seguir viendo» avanza con la serie y no se queda en un episodio viejo a medias', () => {
  see(1, 30); // se dejó a medias y se pasó al siguiente
  see(2, 40);
  assert.deepEqual(resume(), [[7, 1, 3, 0]]);
  see(3, 10);
  assert.deepEqual(resume(), [[7, 1, 3, 10]]);
  see(4, 0.2); // apenas empezado: sigue siendo por donde va
  assert.deepEqual(resume(), [[7, 1, 4, 0.2]]);
});

test('al terminar la temporada toca la siguiente y al terminar la serie sale de la lista', () => {
  see(8, 40, { next: { season: 2, episode: 1, name: '' } });
  assert.deepEqual(resume(), [[7, 2, 1, 0]]);
  assert.deepEqual(resumePoint('ana', 7), { season: 2, episode: 1 });
  see(6, 40, { season: 2, next: null });
  assert.deepEqual(resume(), []);
  assert.equal(resumePoint('ana', 7), null);
});

test('«Reproducir» abre la serie por donde iba, con el idioma en que se veía', () => {
  assert.equal(resumePoint('ana', 7), null);
  see(3, 12, { audioLang: 'en' });
  assert.deepEqual(resumePoint('ana', 7), { season: 1, episode: 3 });
  assert.equal(lastAudioLang('ana', { id: 7, media: 'tv' }), 'en');
  // Historial de antes, que no decía cuál era el siguiente.
  see(4, 40, { next: undefined });
  assert.deepEqual(resumePoint('ana', 7), { season: 1, episode: 4 });
});

test('un especial (temporada 0) no se confunde con la temporada 1', () => {
  see(1, 5);
  see(1, 20, { season: 0 });
  assert.equal(getProgress('ana', { id: 7, media: 'tv', season: 1, episode: 1 }).currentTime, 300);
  assert.equal(getProgress('ana', { id: 7, media: 'tv', season: 0, episode: 1 }).currentTime, 1200);
});

test('con el navegador lleno se sacrifican los subtítulos, no el historial', () => {
  for (let id = 0; id < 40; id += 1) setCachedSub(id, { vtt: 'x'.repeat(100_000) });
  const kept = [...store.keys()].filter(key => key.startsWith('kinora:sub:'));
  assert.ok(kept.length <= 12);
  assert.ok(getCachedSub(39));
  room = [...store.values()].reduce((sum, text) => sum + text.length, 0) + 50;
  see(1, 10);
  assert.equal(listHistory('ana').length, 1);
});

test('lo de la cuenta y lo del equipo se juntan: gana lo más reciente y lo borrado no vuelve', () => {
  const old = see(1, 5);
  const mine = see(2, 5);
  const theirs = { ...old, currentTime: 900, updatedAt: old.updatedAt + 10 };
  const { changed, missing } = mergeHistory('ana', [theirs, { ...mine, currentTime: 1, updatedAt: mine.updatedAt - 10 }], 0);
  assert.equal(changed, true);
  assert.equal(getProgress('ana', { id: 7, media: 'tv', season: 1, episode: 1 }).currentTime, 900);
  assert.equal(getProgress('ana', { id: 7, media: 'tv', season: 1, episode: 2 }).currentTime, 300);
  assert.deepEqual(missing.map(entry => entry.episode), [2]);
  assert.equal(mergeHistory('ana', [theirs, mine], 0).changed, false);

  const at = clearHistory('ana');
  assert.equal(clearedAt('ana'), at);
  assert.equal(mergeHistory('ana', [theirs], at).changed, false);
  assert.deepEqual(listHistory('ana'), []);
  see(3, 5);
  assert.equal(mergeHistory('ana', [], at).missing.length, 1);
});

test('con el reloj del equipo atrasado, lo visto tras borrar se conserva', () => {
  setClockOffset(3_600_000);
  const at = clearHistory('ana');
  see(1, 5);
  assert.equal(mergeHistory('ana', [], at).missing.length, 1);
  assert.equal(listHistory('ana').length, 1);
});
