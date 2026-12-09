import { bufferScale, createPixelBudget } from '../quality.js';
import { bloomPalettes, DEFAULT_BLOOM_PALETTE } from './palettes.js';

const PETAL_COUNT = 11;
const ORIGIN_X = .835;
const ORIGIN_Y = 1.045;
const BEND = .25;
const PINCH = .60;
const RADIUS = 1.34;
const FRAME_INTERVAL = 1000 / 20;
const ANIMATION_SPEED = 1.18;
// Píxeles calculados por fotograma: empieza como antes y crece si sobra tiempo.
const START_COLOR_PIXELS = 72_000;
const MIN_COLOR_PIXELS = 48_000;
const MAX_COLOR_PIXELS = 1_400_000;
const TAU = Math.PI * 2;

const STOPS = [0, .30, .49, .67, .81, .92, 1];
const RAMP_STEPS = 1024;
const ENVELOPE_STEPS = 2048;
const envelope = Float32Array.from({ length: ENVELOPE_STEPS + 1 }, (_, index) =>
  Math.cos(index / ENVELOPE_STEPS * Math.PI / 2) ** PINCH);

function makeRamp(colors) {
  const rgb = colors.map(hex => [1, 3, 5].map(offset => Number.parseInt(hex.slice(offset, offset + 2), 16)));
  const ramp = new Uint8ClampedArray(RAMP_STEPS * 3);
  for (let index = 0, stop = 0; index < RAMP_STEPS; index++) {
    const position = index / (RAMP_STEPS - 1);
    while (position > STOPS[stop + 1]) stop++;
    const start = STOPS[stop];
    const end = STOPS[stop + 1];
    const low = rgb[stop];
    const high = rgb[stop + 1];
    const t = (position - start) / (end - start);
    const blend = t * t * (3 - 2 * t);
    for (let channel = 0; channel < 3; channel++) {
      ramp[index * 3 + channel] = low[channel] + (high[channel] - low[channel]) * blend;
    }
  }
  return ramp;
}

const ramps = new Map(bloomPalettes.map(({ id, colors }) => [id, makeRamp(colors)]));

const petals = Array.from({ length: PETAL_COUNT }, (_, index) => {
  const angle = index * TAU / PETAL_COUNT;
  return {
    length: 1 + .075 * Math.sin(3 * angle + .9) + .05 * Math.cos(5 * angle - 1.4),
    phase: 2 * angle + .8,
  };
});

function prepareField(context, canvas, cssWidth, cssHeight, maxPixels) {
  const scale = bufferScale(cssWidth, cssHeight, maxPixels, 1.5);
  const width = Math.max(1, Math.round(cssWidth * scale));
  const height = Math.max(1, Math.round(cssHeight * scale));
  canvas.width = width;
  canvas.height = height;

  const aspect = Math.max(.72, Math.min(1.48, cssWidth / cssHeight));
  const distance = new Float32Array(width * height);
  const angular = new Float32Array(distance.length);
  const image = context.createImageData(width, height);
  for (let row = 0; row < height; row++) {
    const y = ORIGIN_Y - (row + .5) / height;
    for (let col = 0; col < width; col++) {
      const x = ((col + .5) / width - ORIGIN_X) * aspect;
      const index = row * width + col;
      const radius = Math.hypot(x, y);
      distance[index] = radius;
      angular[index] = Math.atan2(y, x) - .36 + BEND * radius;
      image.data[index * 4 + 3] = 255;
    }
  }
  return { image, distance, angular };
}

function paintBloom(context, field, time, lengths, ramp) {
  const { image, distance, angular } = field;
  const lean = .045 * Math.sin(time * .32);
  const flex = .037 * Math.sin(time * .24 + 1.25);
  for (let index = 0; index < PETAL_COUNT; index++) {
    const petal = petals[index];
    lengths[index] = petal.length + .045 * Math.sin(time * .48 + petal.phase);
  }

  for (let index = 0; index < distance.length; index++) {
    const radius = distance[index];
    const phase = (angular[index] - lean + flex * radius) * PETAL_COUNT / TAU;
    const lobe = Math.round(phase);
    const petal = lengths[(lobe % PETAL_COUNT + PETAL_COUNT) % PETAL_COUNT];
    const edge = Math.round(Math.abs(phase - lobe) * 2 * ENVELOPE_STEPS);
    const reach = RADIUS * petal * (envelope[edge] + .072);
    const t = Math.min(1, Math.sqrt(radius / reach));
    const color = Math.round(t * (RAMP_STEPS - 1)) * 3;
    const pixel = index * 4;
    image.data[pixel] = ramp[color];
    image.data[pixel + 1] = ramp[color + 1];
    image.data[pixel + 2] = ramp[color + 2];
  }

  context.putImageData(image, 0, 0);
}

export function mountBloom(canvas, options) {
  const context = canvas.getContext('2d');
  if (!context) return null;

  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const lengths = new Float32Array(PETAL_COUNT);
  let ramp = ramps.get(options.palette) ?? ramps.get(DEFAULT_BLOOM_PALETTE);
  let paused = options.paused;
  let field;
  let frame = 0;
  const budget = createPixelBudget({
    initial: START_COLOR_PIXELS, min: MIN_COLOR_PIXELS, max: MAX_COLOR_PIXELS, targetMs: 8,
  });
  let last = 0;
  let time = 0;
  let visible = typeof IntersectionObserver !== 'function';
  let destroyed = false;

  function tick(now) {
    frame = requestAnimationFrame(tick);
    const frames = Math.floor((now - last + .25) / FRAME_INTERVAL);
    if (frames < 1) return;
    last += frames * FRAME_INTERVAL;
    time += Math.min(frames, 2) * FRAME_INTERVAL / 1000 * ANIMATION_SPEED;
    const start = performance.now();
    paintBloom(context, field, time, lengths, ramp);
    if (budget.sample(performance.now() - start, field.distance.length)) resize();
  }

  function sync() {
    cancelAnimationFrame(frame);
    if (destroyed || !field || !visible || document.hidden || motion.matches || paused) return;
    last = performance.now();
    frame = requestAnimationFrame(tick);
  }

  function resize() {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (width && height) {
      field = prepareField(context, canvas, width, height, budget.pixels);
      paintBloom(context, field, time, lengths, ramp);
    } else {
      field = undefined;
    }
    sync();
  }

  const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(resize) : null;
  const intersection = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        sync();
      })
    : null;
  sizes?.observe(canvas);
  intersection?.observe(canvas);
  if (!sizes) window.addEventListener('resize', resize);
  motion.addEventListener?.('change', sync);
  document.addEventListener('visibilitychange', sync);
  resize();

  return {
    setOptions({ palette, paused: nextPaused }) {
      const next = ramps.get(palette);
      if (next && next !== ramp) {
        ramp = next;
        if (field) paintBloom(context, field, time, lengths, ramp);
      }
      if (paused !== nextPaused) {
        paused = nextPaused;
        sync();
      }
    },
    destroy() {
      destroyed = true;
      cancelAnimationFrame(frame);
      sizes?.disconnect();
      intersection?.disconnect();
      if (!sizes) window.removeEventListener('resize', resize);
      motion.removeEventListener?.('change', sync);
      document.removeEventListener('visibilitychange', sync);
    },
  };
}
