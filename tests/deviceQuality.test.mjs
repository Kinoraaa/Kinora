import assert from 'node:assert/strict';
import test from 'node:test';
import { capController, fitDevice, smoothHeight, smoothTop } from '../src/lib/deviceQuality.js';
import { sourceOptions, withQuality } from '../src/lib/qualityLevels.js';

const levels = [
  { width: 640, height: 360, bitrate: 8e5 },
  { width: 1280, height: 720, bitrate: 3e6 },
  { width: 1920, height: 800, bitrate: 6e6 },
  { width: 3840, height: 2160, bitrate: 16e6, frameRate: 60, videoCodec: 'hvc1.2.4.L153.B0' }
];
/** Equipo que va bien hasta esa altura de imagen. */
const upTo = height => async ({ video }) => ({ supported: true, smooth: video.height <= height });

test('la calidad automática no pasa de la que el equipo mueve sin tirones', async () => {
  assert.equal(await smoothTop(levels, upTo(1080)), levels[2]);
  assert.equal(await smoothTop(levels, upTo(720)), levels[1]);
  assert.equal(await smoothTop(levels, upTo(4320)), null);
});

test('un equipo muy justo se queda con la más baja, nunca sin video', async () => {
  const none = async () => ({ supported: false, smooth: false });
  assert.equal(await smoothTop(levels, none), levels[0]);
  assert.equal(await smoothTop(levels.slice(1), none), levels[1]);
});

test('sin respuesta clara del navegador no se limita nada', async () => {
  assert.equal(await smoothTop(levels), null);
  assert.equal(await smoothTop(levels, async () => undefined), null);
  assert.equal(await smoothTop(levels, () => { throw new TypeError('contentType'); }), null);
  assert.equal(await smoothTop([], upTo(0)), null);
  assert.equal(await smoothTop([{ bitrate: 2e6 }, { bitrate: 4e6 }], upTo(0)), null);
});

test('se pregunta por el códec y los datos reales del video', async () => {
  const asked = [];
  await smoothTop(levels, async config => { asked.push(config.video); });
  assert.deepEqual(asked.map(video => video.height), [720, 800, 2160]);
  assert.equal(asked[0].contentType, 'video/mp4; codecs="avc1.64001f"');
  assert.equal(asked[0].framerate, 30);
  assert.equal(asked[2].contentType, 'video/mp4; codecs="hvc1.2.4.L153.B0"');
  assert.equal(asked[2].framerate, 60);
});

test('la altura del equipo sale de los escalones normales', async () => {
  assert.equal(await smoothHeight(upTo(1080)), 1080);
  assert.equal(await smoothHeight(upTo(0)), 480);
  assert.equal(await smoothHeight(upTo(2160)), 0);
});

test('con enlaces aparte empieza por uno que el equipo mueva, y el resto sigue en el menú', () => {
  const entry = {
    type: 'mp4', audio: 'es-MX', height: 2160, url: 'https://a/2160', direct: true,
    qualities: [{ type: 'mp4', height: 1080, url: 'https://a/1080', direct: true }, { type: 'mp4', height: 480, url: 'https://a/480', direct: true }]
  };
  const fit = fitDevice(entry, 1080);
  assert.equal(fit.url, 'https://a/1080');
  assert.equal(fit.audio, 'es-MX');
  assert.deepEqual(sourceOptions(fit).map(option => option.height), [2160, 1080, 480]);
  assert.equal(withQuality(fit, 2160).url, 'https://a/2160');
  assert.equal(fitDevice(entry, 0), entry);
  assert.equal(fitDevice(entry, 2160), entry);
  assert.equal(fitDevice(entry, 360), entry);
  assert.equal(fitDevice({ height: 2160 }, 1080).height, 2160);
});

test('el tope por tamaño de pantalla respeta el del equipo', () => {
  class Base { getMaxLevel(index) { return Math.min(index, 2); } }
  let top = -1;
  const Capped = capController(Base, () => top);
  assert.equal(new Capped().getMaxLevel(3), 2);
  top = 1;
  assert.equal(new Capped().getMaxLevel(3), 1);
});
