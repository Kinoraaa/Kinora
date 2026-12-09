import test from 'node:test';
import assert from 'node:assert/strict';
import { createSlowFrameDetector, isVeryLimitedDevice } from '../src/lib/renderBudget.js';

test('unknown and capable mobile/TV hardware keep full quality', () => {
  for (const device of [{}, { hardwareConcurrency: 8, deviceMemory: 8 },
    { hardwareConcurrency: 4 }, { deviceMemory: 2 }]) {
    assert.equal(isVeryLimitedDevice(device), false);
  }
  assert.equal(isVeryLimitedDevice({ hardwareConcurrency: 2 }), true);
  assert.equal(isVeryLimitedDevice({ hardwareConcurrency: 4, deviceMemory: 2 }), true);
});

test('only sustained poor frame delivery triggers fallback', () => {
  const healthy = createSlowFrameDetector();
  for (let i = 0; i < 600; i++) assert.equal(healthy(1000 / 60), false);
  const slow = createSlowFrameDetector();
  for (let i = 0; i < 101; i++) assert.equal(slow(60), false);
  assert.equal(slow(60), true);
});

test('suspension and recovery reset slow windows', () => {
  const detect = createSlowFrameDetector();
  for (let i = 0; i < 68; i++) assert.equal(detect(60), false);
  assert.equal(detect(1000), false);
  for (let i = 0; i < 68; i++) assert.equal(detect(60), false);
  for (let i = 0; i < 130; i++) assert.equal(detect(1000 / 60), false);
  for (let i = 0; i < 68; i++) assert.equal(detect(60), false);
});
