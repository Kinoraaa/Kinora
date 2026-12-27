import assert from 'node:assert/strict';
import test from 'node:test';
import { STRIP, firstRow, seasonSpans, textLines } from '../src/lib/titleLayout.js';

const SHORT = 'x'.repeat(200);
const LONG = 'x'.repeat(520);

test('una sinopsis corta lleva el anuncio alargado y una larga el cuadrado', () => {
  assert.equal(firstRow({ width: 1504, text: SHORT }).mode, 'strip');
  assert.equal(firstRow({ width: 1504, text: LONG }).mode, 'side');
  assert.equal(firstRow({ width: 1504, text: '映'.repeat(260) }).mode, 'side');
});

test('en pantallas de unos 900 px el anuncio va alargado debajo del texto', () => {
  for (const text of [SHORT, LONG]) assert.equal(firstRow({ width: 768, text }).mode, 'stack');
  assert.equal(firstRow({ width: 340, text: LONG, seasons: 8 }).mode, 'stack');
});

test('la fila nunca se sale del ancho, con cualquier cantidad de temporadas', () => {
  for (let width = 320; width <= 1624; width += 8) {
    for (const text of [SHORT, LONG]) for (let seasons = 0; seasons <= 24; seasons += 1) for (const ad of [true, false]) {
      const row = firstRow({ width, text, seasons, ad });
      if (row.mode === 'stack') continue;
      const picks = row.picks.length === 2 ? 449 : row.picks[0] === 'wide' ? 240 : row.picks.length ? 195 : 0;
      const parts = [row.mode === 'strip' ? STRIP : 300, row.panel, row.mode === 'side' && ad ? 324 : 0, picks].filter(Boolean);
      const total = parts.reduce((sum, part) => sum + part, 0) + 14 * (parts.length - 1);
      assert.ok(total <= width, `${width} px, ${seasons} temporadas: ${total}`);
    }
  }
});

test('cada fila de temporadas llena las 12 columnas', () => {
  for (const cols of [1, 2, 3, 4, 6]) {
    for (let count = 1; count <= 24; count += 1) {
      const spans = seasonSpans(count, cols);
      assert.equal(spans.length, count);
      assert.equal(spans.reduce((sum, span) => sum + span, 0), Math.ceil(count / cols) * 12, `${count} en ${cols}`);
    }
  }
});

test('los renglones crecen con el texto y bajan con el ancho', () => {
  assert.ok(textLines(LONG, 420) > textLines(LONG, 752));
  assert.equal(textLines('', 420), 0);
});
