import assert from 'node:assert/strict';
import test from 'node:test';
import { pickSubtitle, pickTrack } from '../src/lib/tracks.js';

const tracks = [
  { name: 'Hindi', lang: 'hin' },
  { name: 'Español (España)', lang: 'spa' },
  { name: 'Español Latino', lang: 'es-419' },
  { name: 'English', lang: 'eng' },
];

test('suena la pista del idioma pedido, con latino y castellano separados', () => {
  assert.equal(pickTrack(tracks, 'en'), 3);
  assert.equal(pickTrack(tracks, 'es-MX'), 2);
  assert.equal(pickTrack(tracks, 'es-ES'), 1);
});

test('sin una pista de ese idioma no se toca nada', () => {
  assert.equal(pickTrack(tracks, 'fr'), -1);
  assert.equal(pickTrack([], 'en'), -1);
  assert.equal(pickTrack(tracks, ''), -1);
});

test('el subtítulo automático es de una persona y de la variante pedida', () => {
  const subs = [
    { file_id: 1, language: 'pt-pt' },
    { file_id: 2, language: 'pt-br', ai_translated: true },
    { file_id: 3, language: 'pt-br' },
    { file_id: 4, language: 'en' },
  ];
  assert.equal(pickSubtitle(subs, 'pt-BR').file_id, 3);
  assert.equal(pickSubtitle(subs.slice(0, 1), 'pt-BR').file_id, 1);
  assert.equal(pickSubtitle(subs, 'fr'), null);
});
