import assert from 'node:assert/strict';
import test from 'node:test';
import { bufferedTrack, holeJumpTarget, liveResumeTarget } from '../src/lib/playbackBuffer.js';

const ranges = (...intervals) => ({
  length: intervals.length,
  start: i => intervals[i][0],
  end: i => intervals[i][1],
});

test('resuming in a gap hides the buffer left by playback at another position', () => {
  assert.equal(bufferedTrack(ranges([0, 20], [98, 107]), 150, 69), 'none');
});

test('the gray track follows the loaded interval at the resumed position', () => {
  const loaded = ranges([0, 30], [65, 90], [105, 130]);
  assert.equal(bufferedTrack(loaded, 150, 69),
    'linear-gradient(90deg, transparent 43.333%, var(--sp-buffer-color) 43.333%, '
    + 'var(--sp-buffer-color) 60.000%, transparent 60.000%)');
  assert.equal(bufferedTrack(loaded, 150, 90), 'none');
});

test('a stall at the end of a range jumps over a missing segment', () => {
  // Medido en el reproductor: atascado en 731.94 con el tramo acabando en 732.01.
  assert.equal(holeJumpTarget(ranges([696, 732.01], [738, 760]), 731.94), 738.05);
  assert.equal(holeJumpTarget(ranges([696, 732.01], [738, 760]), 732.01), 738.05);
});

test('no jump while there is video at the playhead or the hole is too large', () => {
  assert.equal(holeJumpTarget(ranges([696, 732.01], [738, 760]), 720), null);
  assert.equal(holeJumpTarget(ranges([696, 732.01], [760, 790]), 731.94), null);
  assert.equal(holeJumpTarget(ranges([696, 732.01]), 731.94), null);
  assert.equal(holeJumpTarget(ranges([696, 732.01], [738, 738.5]), 731.94), null);
  assert.equal(holeJumpTarget(ranges(), 0), null);
});

test('a media reset or an invalid duration clears the visual buffer', () => {
  assert.equal(bufferedTrack(ranges(), 150, 69), 'none');
  assert.equal(bufferedTrack(ranges([0, 20]), Infinity, 0), 'none');
});

test('un canal que estuvo en pausa vuelve cerca del directo',() => {
  assert.equal(liveResumeTarget(ranges([835, 855]), 101.6), 843);
  assert.equal(liveResumeTarget(ranges([835, 840]), 101.6), 835.05);
  // Sigue habiendo video donde quedó, o solo está cargando: no se toca.
  assert.equal(liveResumeTarget(ranges([90, 110], [835, 855]), 101.6), null);
  assert.equal(liveResumeTarget(ranges([80, 101.6]), 101.6), null);
  assert.equal(liveResumeTarget(ranges(), 101.6), null);
});
