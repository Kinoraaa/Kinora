import assert from 'node:assert/strict';
import test from 'node:test';
import { createContinuity, readTracks } from '../src/lib/fmp4Continuity.js';
import { landsAfterGap } from '../src/lib/playbackBuffer.js';

const FRAME = 3750; // 1/24 s a 90 kHz
const NON_SYNC = 0x10000;

function box(type, ...parts) {
  const body = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(8 + body);
  new DataView(out.buffer).setUint32(0, out.length);
  out.set([...type].map(c => c.charCodeAt(0)), 4);
  let at = 8;
  parts.forEach(p => { out.set(p, at); at += p.length; });
  return out;
}

function u32(...values) {
  const out = new Uint8Array(values.length * 4);
  values.forEach((v, i) => new DataView(out.buffer).setUint32(i * 4, v >>> 0));
  return out;
}

// Segmento de video como el del origen: 192 muestras, sin keyframe al inicio.
function segment(tfdtSeconds, { firstSync = false, samples = 192 } = {}) {
  const tfhd = box('tfhd', u32(0x000028, 1, FRAME, NON_SYNC));
  const tfdt = box('tfdt', u32(0, Math.round(tfdtSeconds * 90000)));
  const trun = box('trun', u32(0x000005, samples, 0, firstSync ? 0 : NON_SYNC));
  const moof = box('moof', box('mfhd', u32(0, 1)), box('traf', tfhd, tfdt, trun));
  const file = new Uint8Array([...box('styp', u32(0)), ...moof, ...box('mdat', u32(0))]);
  return file.buffer;
}

const startOf = buffer => readTracks(buffer).tracks.get(1)[0].tfdt / 90000;

test('chains a jittered segment to where the previous one ended', () => {
  const align = createContinuity();
  const first = segment(88.208);
  const next = segment(96.042);
  assert.equal(align('main', 11, 0, first), 0);
  assert.equal(align('main', 12, 0, next), 1);
  assert.equal(startOf(next).toFixed(3), '96.208');
});

test('leaves segments alone after a seek, a discontinuity or a big jump', () => {
  const align = createContinuity();
  align('main', 11, 0, segment(88.208));
  const skipped = segment(104.042);
  assert.equal(align('main', 13, 0, skipped), 0);
  const otherPeriod = segment(112.1);
  assert.equal(align('main', 14, 1, otherPeriod), 0);
  const jump = segment(130);
  assert.equal(align('main', 15, 1, jump), 0);
  assert.equal(startOf(jump), 130);
});

test('segments that start on a keyframe are not shifted', () => {
  const align = createContinuity();
  align('main', 1, 0, segment(0.083));
  const keyed = segment(8.2, { firstSync: true });
  assert.equal(align('main', 2, 0, keyed), 0);
  assert.equal(startOf(keyed), 8.2);
});

test('non fMP4 payloads are ignored', () => {
  const align = createContinuity();
  const ts = new Uint8Array(376).fill(0x47).buffer;
  assert.equal(align('main', 1, 0, ts), 0);
});

test('a resume position inside a small gap can start right away', () => {
  const ranges = (...intervals) => ({
    length: intervals.length,
    start: i => intervals[i][0],
    end: i => intervals[i][1],
  });
  assert.equal(landsAfterGap(ranges([0.1, 8], [90.2, 96.2]), 88.7), true);
  assert.equal(landsAfterGap(ranges([88, 96]), 88.7), false);
  assert.equal(landsAfterGap(ranges([0.1, 8], [99, 120]), 88.7), false);
});
