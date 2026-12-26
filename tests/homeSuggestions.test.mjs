import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { pickSuggestions } from '../src/lib/homeSuggestions.js';

const general = [{ id: 1 }];
const mine = [{ id: 2 }];

test('con sesión se espera a las personales en vez de enseñar unas y cambiarlas', () => {
  const wait = { general, wantsPersonal: true, late: false };
  assert.equal(pickSuggestions({ ...wait, personal: null }), null);
  assert.equal(pickSuggestions({ ...wait, personal: mine }), mine);
  assert.equal(pickSuggestions({ ...wait, personal: [] }), general);
  assert.equal(pickSuggestions({ ...wait, personal: null, late: true }), general);
  assert.equal(pickSuggestions({ general, personal: null, wantsPersonal: false, late: false }), general);
  assert.equal(pickSuggestions({ general: [], personal: null, wantsPersonal: false, late: false }), null);
});

test('el QR de la TV queda por encima del inicio de sesión y del aviso de cookies', () => {
  const layer = (file, rule) => {
    const css = readFileSync(new URL(`../src/components/${file}`, import.meta.url), 'utf8');
    return Number(`\n${css}`.split(`\n${rule} {`)[1].split('}')[0].match(/z-index: (\d+)/)[1]);
  };
  const qr = layer('TvRemoteHost.css', '.tv-link');
  assert.ok(qr > layer('AccountButton.css', '.auth'));
  assert.ok(qr > 10000);
});
