import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { linkWithPhone } from '../src/lib/tvSignIn.js';

const USER = { id: 'google:1', name: 'Prueba' };
const now = () => Promise.resolve();

/** Un televisor sin puente: `answers` son los estados que devuelve cada sondeo. */
function tv(answers, { onShow = detail => detail.reply(true) } = {}) {
  const events = [];
  const sent = [];
  globalThis.window = {
    dispatchEvent(event) {
      events.push(event.type);
      if (event.type === 'kinora:tv-signin') onShow(event.detail);
    },
  };
  globalThis.fetch = async (path, { body } = {}) => {
    sent.push([path, body && JSON.parse(body)]);
    if (path.endsWith('/start')) return Response.json({ ok: true, id: 'a'.repeat(32), code: '123456', expires_in: 300 });
    if (path.endsWith('/redeem')) {
      const status = answers.shift();
      if (!status) throw new TypeError('sin conexión');
      return Response.json({ ok: status < 300 }, { status });
    }
    return Response.json({ ok: true, user: USER });
  };
  return { events, sent };
}

test('espera el permiso del celular, aguanta cortes y entra con la cuenta', async () => {
  const { events, sent } = tv([202, 0, 503, 200]);
  assert.deepEqual(await linkWithPhone(now), { user: USER });
  assert.deepEqual(events, ['kinora:tv-signin', 'kinora:tv-signin-done']);
  const [start, redeem] = [sent[0][1], sent[1][1]];
  assert.match(start.proof_hash, /^[0-9a-f]{64}$/);
  // La prueba solo sale del televisor al canjear.
  assert.deepEqual(Object.keys(start), ['proof_hash']);
  assert.match(redeem.proof, /^[0-9a-f]{64}$/);
  assert.notEqual(redeem.proof, start.proof_hash);
});

test('cancelar o dejar vencer el código no abre sesión', async () => {
  tv([202], { onShow: detail => { detail.reply(true); detail.cancel(); } });
  assert.deepEqual(await linkWithPhone(now), { error: 'cancelled' });
  tv([410]);
  assert.deepEqual(await linkWithPhone(now), { error: 'timeout' });
  tv([404]);
  assert.deepEqual(await linkWithPhone(now), { error: 'session_failed' });
  tv([], { onShow() {} });
  assert.deepEqual(await linkWithPhone(now), { error: 'session_failed' });
});

test('el aviso de navegador viejo se escribe con sintaxis que ese navegador entiende', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(code => code.includes('KinoraTV'));
  assert.ok(script);
  assert.doesNotMatch(script, /=>|`|\b(?:const|let|async|class)\b|\?\.|\?\?|catch\s*\{/);
});

test('la app de TV pide 1280 de ancho, menos en Fire TV, que usa el de su pantalla', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(code => code.includes('KinoraTV'));
  const width = (userAgent, content = 'width=device-width') => {
    const meta = { content };
    new Function('navigator', 'document', script)({ userAgent, language: 'es' }, { querySelector: () => meta });
    return meta.content;
  };
  const app = model => `Mozilla/5.0 (Linux; Android 9; ${model}; wv) Chrome/120.0.0.0 Safari/537.36 KinoraTV/1.0.0 (Android TV)`;
  assert.equal(width(app('BRAVIA 4K')), 'width=1280');
  // La app ya instalada pone 1280 antes de que corra esto.
  assert.equal(width(app('AFTKA Build/PS7633'), 'width=1280'), 'width=device-width');
  assert.equal(width('Mozilla/5.0 (X11; Linux x86_64) Chrome/120.0.0.0 Safari/537.36'), 'width=device-width');
});
