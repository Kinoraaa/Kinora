import test from 'node:test';
import assert from 'node:assert/strict';
import { queueFor, sagaBlocks } from '../src/lib/sagaQueue.js';

const SAGAS = [
  { slug: 'equipo', tracks: [{ key: 'main', ids: [1, 2, 9] }] },
  { slug: 'mutantes', tracks: [{ key: 'vieja', ids: [6, 5] }, { key: 'nueva', ids: [7, 9, 5] }] },
  { slug: 'sola', tracks: [{ key: 'main', ids: [20] }] }
];
const ask = (id, trail, hidden = []) => queueFor({
  sagas: SAGAS,
  id,
  trail,
  visible: ids => ids.filter(entry => !hidden.includes(entry)),
  // Por estreno: de menor a mayor; en orden de la historia: como viene.
  entriesOf: (_, ids, order) => (order === 'release' ? [...ids].sort((a, b) => a - b) : ids).map(entry => ({ id: entry })),
  filtered: (_, entries, filter) => (filter === 'impares' ? entries.filter(entry => entry.id % 2) : entries)
});
const ids = queue => queue.entries.map(entry => entry.id);

test('sin pistas: toda la saga por estreno, con su sitio marcado', () => {
  const queue = ask(5);
  assert.equal(queue.slug, 'mutantes');
  assert.deepEqual(ids(queue), [5, 6, 7, 9]);
  assert.equal(queue.index, 0);
});

test('un título en dos sagas sigue la que se estaba viendo', () => {
  assert.equal(ask(9).slug, 'equipo');
  assert.equal(ask(9, { slug: 'mutantes' }).slug, 'mutantes');
  assert.equal(ask(9, { slug: 'sola', order: 'chronological' }).order, 'release');
});

test('respeta la continuidad y el orden de la página de la saga', () => {
  assert.deepEqual(ids(ask(5, { slug: 'mutantes', order: 'chronological' })), [6, 5]);
  assert.deepEqual(ids(ask(5, { slug: 'mutantes', order: 'chronological', track: 'nueva' })), [7, 9, 5]);
  // La continuidad guardada no tiene este título: se usa la suya.
  assert.deepEqual(ids(ask(6, { slug: 'mutantes', order: 'chronological', track: 'nueva' })), [6, 5]);
});

test('el filtro solo cuenta si deja dentro lo que se reproduce', () => {
  assert.deepEqual(ids(ask(5, { slug: 'mutantes', filter: 'impares' })), [5, 7, 9]);
  assert.deepEqual(ids(ask(6, { slug: 'mutantes', filter: 'impares' })), [5, 6, 7, 9]);
});

test('sin lista cuando no hay nada más que ver', () => {
  assert.equal(ask(99), null);
  assert.equal(ask(20), null);
  assert.equal(ask(1, {}, [2, 9]), null);
  assert.equal(ask(5, {}, [5]), null); // oculto por el control parental
});

test('la galería reparte todas las sagas en orden, sin perder ninguna', () => {
  for (let n = 0; n <= 40; n += 1) {
    const items = Array.from({ length: n }, (_, index) => index);
    const blocks = sagaBlocks(items);
    assert.deepEqual(blocks.flatMap(block => block.items), items);
    // El último bloque puede quedar corto, pero nunca con más de cuatro: su fila se llena igual.
    blocks.forEach(block => assert.ok(block.items.length && (block.shape !== 'rest' || block.items.length <= 4)));
  }
  assert.ok(!sagaBlocks([1, 2, 3, 4, 5, 6, 7, 8], false).some(block => block.shape === 'ad'));
});
