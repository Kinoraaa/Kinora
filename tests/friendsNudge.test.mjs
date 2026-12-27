import test from 'node:test';
import assert from 'node:assert/strict';
import { newestUnread, nudgeDue } from '../src/lib/friendsNudge.js';

const state = (extra = {}) => ({ friends: [], tickets: [], incoming: [], ...extra });

test('elige el chat sin leer más reciente, sea de un amigo o de Kinora', () => {
  assert.equal(newestUnread(state()), null);
  assert.equal(newestUnread(state({ friends: [{ key: 'a', unread: 0, last: { at: 90 } }] })), null);
  assert.deepEqual(newestUnread(state({
    friends: [{ key: 'a', unread: 1, last: { at: 10 } }],
    tickets: [{ key: 'fb:1', unread: 2, last: { at: 20 } }, { key: 'fb:2', unread: 0, last: null }]
  })), { key: 'fb:1', at: 20 });
  assert.deepEqual(newestUnread(state({ incoming: [{ id: 1, at: 5 }] })), { key: '', at: 5 });
});

test('al cerrarla solo vuelve con algo nuevo o pasadas 12 horas', () => {
  const hour = 3600000;
  const newest = { key: 'a', at: 10 };
  assert.equal(nudgeDue(null, null), false);
  assert.equal(nudgeDue(newest, null), true);
  assert.equal(nudgeDue(newest, { at: 10, when: 0 }, hour), false);
  assert.equal(nudgeDue({ key: 'a', at: 11 }, { at: 10, when: 0 }, hour), true);
  assert.equal(nudgeDue(newest, { at: 10, when: 0 }, 13 * hour), true);
});
