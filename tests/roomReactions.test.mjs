import test from 'node:test';
import assert from 'node:assert/strict';
import { reactionBody, readReaction, withReactions } from '../src/lib/roomReactions.js';

const say = (id, uid) => ({ id, uid, text: 'hola' });
const mark = (id, uid, to, emoji, on = true) => ({ id, uid, text: '', reaction: readReaction({ r: reactionBody(to, emoji, on) }) });

test('las reacciones se juntan con su mensaje y no salen como mensajes', () => {
  const list = withReactions([say(1, 'a'), mark(2, 'b', 1, '❤️'), mark(3, 'a', 1, '❤️'), say(4, 'b'), mark(5, 'b', 1, '🔥')], 'b');
  assert.deepEqual(list.map(m => m.id), [1, 4]);
  assert.deepEqual(list[0].reactions, [{ e: '❤️', n: 2, me: true }, { e: '🔥', n: 1, me: true }]);
  assert.equal(list[1].reactions, undefined);
});

test('quitarla vale aunque los mensajes lleguen en otro orden, y repetirla no suma', () => {
  const [one] = withReactions([mark(4, 'b', 1, '👍', false), say(1, 'a'), mark(3, 'b', 1, '👍'), mark(5, 'c', 1, '👍'), mark(6, 'c', 1, '👍')], 'b');
  assert.deepEqual(one.reactions, [{ e: '👍', n: 1, me: false }]);
});

test('lo que no es un emoji, o apunta a un mensaje que no existe, se ignora', () => {
  for (const r of [null, {}, { m: '1', e: '👍' }, { m: 1, e: 'hola' }, { m: 1, e: '<b>' }, { m: 1, e: '5' }, { m: 1, e: '👍'.repeat(13) }]) assert.equal(readReaction({ r }), null);
  assert.ok(['❤️', '👨‍👩‍👧', '👍🏽', '😮‍💨'].every(e => readReaction({ r: { m: 1, e, x: 1 } })));
  assert.deepEqual(withReactions([say(5, 'a'), mark(6, 'b', 9, '👍')]), [say(5, 'a')]);
});
