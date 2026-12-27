import assert from 'node:assert/strict';
import test from 'node:test';
import { GENRE_SHAPES, TV_GENRE_SHAPES, dailyPicks, genreTiles, heroPicks, mosaic, readable, resumeList, resumeState } from '../src/lib/movieShowcase.js';

const movie = (id, extra = {}) => ({ id, title: `Peli ${id}`, poster: 'p', backdrop: 'b', date: '2020-01-01', genre_ids: [28], ...extra });

test('las tiras muestran primero lo que ya se estrenó, sin repetir ni dejar huecos', () => {
  const picks = heroPicks([movie(1, { date: '2999-01-01' }), movie(2), movie(2), movie(3, { backdrop: null }), movie(4)]);
  assert.deepEqual(picks.map(item => item.id), [2, 4, 1]);
});

test('un título sin traducir solo sale en los idiomas con alfabeto propio', () => {
  assert.equal(readable({ title: 'किंग' }, 'es'), false);
  assert.equal(readable({ title: 'किंग' }, 'hi'), true);
  assert.equal(readable({ title: '1917' }, 'es'), true);
  assert.equal(readable({ title: 'Être et avoir' }, 'fr'), true);
});

test('el mosaico usa todos los títulos una vez y nunca deja una pareja a medias', () => {
  for (let size = 0; size <= 21; size += 1) {
    const blocks = mosaic(Array.from({ length: size }, (_, index) => movie(index + 1)));
    assert.deepEqual(blocks.flatMap(block => block.items.map(item => item.id)), Array.from({ length: size }, (_, i) => i + 1));
    assert.ok(blocks.every(block => block.items.length === (block.shape === 'pair' ? 2 : 1)));
  }
});

test('cada género lleva su propio fondo y el modo seguro quita el terror', () => {
  const genres = [{ id: 28, name: 'Acción' }, { id: 27, name: 'Terror' }, { id: 80, name: 'Crimen' }];
  const pool = [movie(1, { genre_ids: [28, 80], backdrop: 'a' }), movie(2, { genre_ids: [80], backdrop: 'c' })];
  assert.deepEqual(genreTiles(genres, pool).map(tile => [tile.id, tile.image]), [[28, 'a'], [27, ''], [80, 'c']]);
  assert.deepEqual(genreTiles(genres, pool, true).map(tile => tile.id), [28, 80]);
});

test('las sagas del día no se repiten y cambian al día siguiente', () => {
  const list = Array.from({ length: 11 }, (_, index) => index);
  for (let day = 0; day < 30; day += 1) assert.equal(new Set(dailyPicks(list, 4, day)).size, 4);
  assert.notDeepEqual(dailyPicks(list, 4, 1), dailyPicks(list, 4, 2));
  assert.deepEqual(dailyPicks([1, 2], 4), [1, 2]);
});

test('lo que falta por ver nunca baja de un minuto', () => {
  assert.deepEqual(resumeState({ duration: 7200, currentTime: 3600 }), { minutes: 60, progress: 0.5 });
  assert.equal(resumeState({ duration: 100, currentTime: 99 }).minutes, 1);
  assert.equal(resumeState({}).progress, 0);
});

test('en la ficha sale primero el título abierto y cada serie una sola vez, con su último episodio', () => {
  const entries = [{ id: 1, media: 'movie' }, { id: 7, media: 'tv', episode: 4 }, { id: 7, media: 'tv', episode: 3 }, { id: 7, media: 'movie' }];
  const keys = resumeList(entries, { id: 7, media: 'tv' }).map(entry => [entry.media, entry.id, entry.episode]);
  assert.deepEqual(keys, [['tv', 7, 4], ['movie', 1, undefined], ['movie', 7, undefined]]);
  assert.deepEqual(resumeList(), []);
});

test('Series usa sus géneros con las mismas siluetas y en el mismo orden que Películas', () => {
  assert.deepEqual(TV_GENRE_SHAPES.map(([, shape]) => shape), GENRE_SHAPES.map(([, shape]) => shape));
  const tiles = genreTiles([{ id: 10765, name: 'Ciencia ficción y fantasía' }, { id: 28, name: 'Acción' }], [], false, TV_GENRE_SHAPES);
  assert.deepEqual(tiles.map(tile => [tile.id, tile.shape]), [[10765, 'planet']]);
});
