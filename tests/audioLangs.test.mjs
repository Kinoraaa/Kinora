import assert from 'node:assert/strict';
import test from 'node:test';
import { AUDIO_LANGS, STREAM_LANG_CODES, streamLangFor, UI_LANG_OPTIONS } from '../src/lib/audioLangs.js';

test('el audio que se pide siempre es uno que la web ofrece', () => {
  assert.deepEqual(AUDIO_LANGS.map(row => row.code), STREAM_LANG_CODES);
  for (const { key } of UI_LANG_OPTIONS) assert.ok(STREAM_LANG_CODES.includes(streamLangFor(key)), key);
});

test('cada idioma pide el suyo y nunca el de al lado', () => {
  assert.equal(streamLangFor('pt-BR'), 'pt-BR');
  assert.equal(streamLangFor('es-MX'), 'es-MX');
  assert.equal(streamLangFor('es-ES'), 'es-ES');
  assert.equal(streamLangFor('fr'), 'fr');
});
