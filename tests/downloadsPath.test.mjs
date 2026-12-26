import test from 'node:test';
import assert from 'node:assert/strict';
import { downloadsPath, isDownloadsPath } from '../src/lib/appDownloads.js';

test('el enlace de descargas se reconoce en los dos idiomas', () => {
  for (const locale of ['es', 'es-MX', 'en', 'pt']) assert.equal(isDownloadsPath(downloadsPath(locale)), true);
  assert.equal(downloadsPath('es-MX'), '/descarga');
  assert.equal(downloadsPath('en'), '/download');
  assert.equal(isDownloadsPath('/Descarga/'), true);
  for (const path of ['/', '', '/descarga/otra', '/peliculas/download']) assert.equal(isDownloadsPath(path), false);
});
