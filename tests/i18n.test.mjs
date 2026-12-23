import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { ROUTE_WORDS } from '../src/i18n/routeWords.js';

const FOLDER = new URL('../src/i18n/locales/', import.meta.url);
const locales = Object.fromEntries(await Promise.all(readdirSync(FOLDER).map(async file =>
  [file.replace('.js', ''), (await import(new URL(file, FOLDER))).default])));
const keys = (node, path = '') => Object.entries(node).flatMap(([key, value]) =>
  (value && typeof value === 'object' ? keys(value, `${path}${key}.`) : [path + key]));

test('las palabras de las URL coinciden con cada diccionario', () => {
  assert.deepEqual(Object.keys(ROUTE_WORDS).sort(), Object.keys(locales).sort());
  for (const [code, dict] of Object.entries(locales)) {
    assert.deepEqual(ROUTE_WORDS[code], [dict.home.movies, dict.home.series, dict.nav.list, dict.nav.history], code);
  }
});

test('el español no necesita el inglés de respaldo', () => {
  const spanish = new Set(keys(locales.es));
  assert.deepEqual(keys(locales.en).filter(key => !spanish.has(key)), []);
});
