// Missing hardware hints must not downgrade otherwise capable browsers.
export function isVeryLimitedDevice(device = globalThis.navigator ?? {}) {
  const cores = Number(device.hardwareConcurrency) || 0;
  const memory = Number(device.deviceMemory) || 0;
  return (cores > 0 && cores <= 2) || (memory > 0 && memory <= 2 && cores > 0 && cores <= 4);
}

// Require three consecutive slow windows; ignore suspension and isolated stalls.
export function createSlowFrameDetector() {
  let elapsed = 0;
  let frames = 0;
  let slowWindows = 0;
  return delta => {
    if (delta <= 0 || delta > 250) {
      elapsed = frames = slowWindows = 0;
      return false;
    }
    elapsed += delta;
    frames++;
    if (elapsed < 2000) return false;
    slowWindows = elapsed / frames > 50 ? slowWindows + 1 : 0;
    elapsed = frames = 0;
    return slowWindows >= 3;
  };
}
