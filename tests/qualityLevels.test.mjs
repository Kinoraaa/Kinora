import assert from 'node:assert/strict';
import test from 'node:test';
import { preferredOption, qualityOptions } from '../src/lib/qualityLevels.js';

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
