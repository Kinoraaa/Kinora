import assert from 'node:assert/strict';
import test from 'node:test';
import {
  levelsOver, preferredOption, qualityOptions, sourceOptions, standardHeight, withQuality
} from '../src/lib/qualityLevels.js';

test('las calidades van de mayor a menor, sin repetir y sin el «0k» de los canales de una sola', () => {
  assert.deepEqual(qualityOptions([{ bitrate: 0 }]), []);
  const options = qualityOptions([
    { height: 360, bitrate: 8e5 }, { height: 1080, bitrate: 5e6 }, { height: 360, bitrate: 6e5 }, { bitrate: 1_250_000 }
  ]);
  assert.deepEqual(options.map(option => [option.label, option.level]), [['1080p', 1], ['360p', 0], ['1.3 Mbps', 3]]);
});

test('la calidad elegida en un canal se busca en el siguiente, nunca por encima', () => {
  const options = qualityOptions([{ height: 720, bitrate: 3 }, { height: 480, bitrate: 2 }, { height: 240, bitrate: 1 }]);
  assert.equal(preferredOption(options, 480).label, '480p');
  assert.equal(preferredOption(options, 360).label, '240p');
  assert.equal(preferredOption(options, 144).label, '240p');
  assert.equal(preferredOption(options, 0), null);
  assert.equal(preferredOption(options.slice(0, 1), 480), null);
});

test('una película de cine ancho se llama por su calidad real', () => {
  assert.equal(standardHeight(1920, 800), 1080);
  assert.equal(standardHeight(1280, 536), 720);
  assert.equal(standardHeight(0, 0), 0);
  assert.deepEqual(qualityOptions([{ width: 1280, height: 536, bitrate: 2 }, { width: 1920, height: 804, bitrate: 4 }])
    .map(option => option.label), ['1080p', '720p']);
});

test('se quita lo que pasa del tope, pero nunca todo', () => {
  const levels = [{ width: 1280, height: 720 }, { width: 3840, height: 1600 }, { width: 2560, height: 1440 }];
  assert.deepEqual(levelsOver(levels, 1080), [2, 1]);
  assert.deepEqual(levelsOver(levels, 0), []);
  assert.deepEqual(levelsOver(levels.slice(1), 1080), []);
});

test('las calidades en enlaces aparte se listan de mayor a menor y se cambia de enlace sin perder lo demás', () => {
  const entry = {
    type: 'ts', direct: false, proxy_url: '/a', height: 1080, codec: 'hevc', feedback: 'x',
    qualities: [{ type: 'ts', direct: false, proxy_url: '/c', height: 480 }, { type: 'ts', direct: false, proxy_url: '/b', height: 720 }]
  };
  assert.deepEqual(sourceOptions(entry).map(option => option.label), ['1080p', '720p', '480p']);
  assert.deepEqual(sourceOptions({ height: 720 }), []);
  const low = withQuality(entry, 720);
  assert.deepEqual([low.proxy_url, low.height, low.codec, low.picked, low.feedback], ['/b', 720, 'hevc', true, undefined]);
  for (const height of [0, 1080, 360]) assert.equal(withQuality(entry, height), entry);
});
