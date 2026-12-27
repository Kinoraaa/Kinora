import test from 'node:test';
import assert from 'node:assert/strict';
import { hasTvModel, inTvApp, isTvAppOnTv, isTvDevice, maybeTvDevice } from '../src/lib/tvDevice.js';

const HIDDEN = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36';
const PHONE = HIDDEN.replace('Safari', 'Mobile Safari');
const PC = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/159.0.0.0 Safari/537.36';
const screen = (width, height, angle = 0) => ({ width, height, orientation: { angle } });

test('una TV que oculta el modelo y dice ser táctil se reconoce por la pantalla', () => {
  const tv = { userAgent: HIDDEN, maxTouchPoints: 5 };
  for (const [w, h] of [[960, 540], [1280, 720], [1920, 1080]]) assert.equal(isTvDevice(tv, screen(w, h)), true);
  assert.equal(isTvDevice(tv, undefined), false);
  assert.equal(maybeTvDevice(tv), true);
});

test('tabletas, celulares y PC no pasan por TV', () => {
  const tablet = { userAgent: HIDDEN, maxTouchPoints: 5 };
  assert.equal(isTvDevice(tablet, screen(1280, 800)), false);
  assert.equal(isTvDevice(tablet, screen(800, 1280)), false);
  assert.equal(isTvDevice(tablet, screen(1280, 720, 90)), false);
  assert.equal(isTvDevice({ userAgent: PHONE, maxTouchPoints: 5 }, screen(960, 540)), false);
  assert.equal(isTvDevice({ userAgent: PC, maxTouchPoints: 0 }, screen(1920, 1080)), false);
  assert.equal(maybeTvDevice({ userAgent: PHONE, maxTouchPoints: 5 }), false);
});

test('el modelo real que da el navegador delata a la TV', async () => {
  const ask = (model, userAgent = HIDDEN) => hasTvModel({
    userAgent, userAgentData: { getHighEntropyValues: async () => ({ model }) },
  });
  assert.equal(await ask('HiDPTAndroid Hi3751V350'), true);
  assert.equal(await ask('SM-X200'), false);
  assert.equal(await ask('Smart TV', PC), false);
  assert.equal(await hasTvModel({ userAgent: HIDDEN }), false);
});

test('en la app el modo TV es fijo en un televisor, pero no en un celular', () => {
  const app = (model, extra = {}) => ({
    userAgent: `Mozilla/5.0 (Linux; Android 11; ${model} Build/X; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/90.0.4430.91 Safari/537.36 KinoraTV/1.0.0 (Android TV)`,
    maxTouchPoints: 5, ...extra,
  });
  assert.equal(isTvAppOnTv(app('Smart TV'), undefined), true);
  assert.equal(isTvAppOnTv(app('T95ZPLUS'), screen(960, 540)), true);
  assert.equal(isTvAppOnTv(app('T95ZPLUS', { maxTouchPoints: 0 }), undefined), true);
  assert.equal(isTvAppOnTv(app('SM-A546B'), screen(915, 412, 90)), false);
  assert.equal(isTvAppOnTv({ userAgent: HIDDEN, maxTouchPoints: 0 }, screen(960, 540)), false);
  // Con la app sí se nota quién es, aunque el puente con la página no haya cargado.
  assert.equal(inTvApp(app('SM-A546B')), true);
  assert.equal(inTvApp({ userAgent: HIDDEN }), false);
});
