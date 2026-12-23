import assert from 'node:assert/strict';
import test from 'node:test';
import { castContentType, castSource, castSupported } from '../src/lib/cast.js';

test('solo se envían a la TV las fuentes que pasan por Kinora', () => {
  assert.deepEqual(castSource({ proxy_url: '/api/hls?p=abc&k=2' }), { p: 'abc', k: 2 });
  // Fuente directa del CDN con respaldo: la TV usa el respaldo.
  assert.deepEqual(castSource({ url: 'https://cdn.example/a.m3u8', proxy_url: '/api/hls?p=abc&k=0' }), { p: 'abc', k: 0 });
  assert.equal(castSource({ url: 'https://cdn.example/a.m3u8?p=abc&k=0' }), null);
  assert.equal(castSource({ url: '/api/hls?u=x&s=y&p=abc' }), null);
  assert.equal(castSource(null), null);
});

test('el tipo que recibe la TV', () => {
  assert.equal(castContentType({}), 'application/x-mpegurl');
  assert.equal(castContentType({ type: 'mp4' }), 'video/mp4');
  assert.equal(castContentType({ type: 'ts' }), '');
});

test('fuera del navegador no hay transmisión', () => {
  assert.equal(castSupported(), false);
});
