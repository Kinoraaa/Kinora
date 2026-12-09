import assert from 'node:assert/strict';
import test from 'node:test';
import { bufferedTrack } from '../src/lib/playbackBuffer.js';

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

test('a media reset or an invalid duration clears the visual buffer', () => {
  assert.equal(bufferedTrack(ranges(), 150, 69), 'none');
  assert.equal(bufferedTrack(ranges([0, 20]), Infinity, 0), 'none');
});
