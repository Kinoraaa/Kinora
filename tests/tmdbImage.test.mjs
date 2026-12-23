import test from 'node:test';
import assert from 'node:assert/strict';
import { posterSources, tmdbSize } from '../src/lib/tmdbImage.js';

const POSTER = 'https://image.tmdb.org/t/p/w500/abc.jpg';

test('solo cambia el tamaño de las imágenes de TMDB', () => {
  assert.equal(tmdbSize(POSTER, 'w92'), 'https://image.tmdb.org/t/p/w92/abc.jpg');
  assert.equal(tmdbSize('/api/pimg/1.webp', 'w92'), '/api/pimg/1.webp');
  assert.equal(tmdbSize(undefined, 'w92'), undefined);
});

test('el catálogo ofrece dos tamaños y el modo de optimización uno pequeño', () => {
  assert.match(posterSources(POSTER).srcSet, /w342\/abc\.jpg 342w, .*w500\/abc\.jpg 500w/);
  assert.deepEqual(posterSources(POSTER, 'w185'), { src: 'https://image.tmdb.org/t/p/w185/abc.jpg' });
  const chico = POSTER.replace('w500', 'w342');
  assert.deepEqual(posterSources(chico), { src: chico });
  assert.deepEqual(posterSources('/otra.png'), { src: '/otra.png' });
});
