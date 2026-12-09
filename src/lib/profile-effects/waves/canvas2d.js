import { createEdgeGlow } from './edge-glow.js';
import { bufferScale, createPixelBudget } from '../quality.js';

const CHARGE_DURATION = .52;
const TRAVEL_DURATION = 1.42;
const PULSE_DURATION = CHARGE_DURATION + TRAVEL_DURATION;
const PULSE_PERIOD = 9;
const PULSE_FRAME_INTERVAL = 1000 / 30;
const REST_FRAME_INTERVAL = 1000 / 15;
// Superficie calculada por píxel: empieza como antes (~220 px de lado) y crece
// si el equipo va sobrado; el borde luminoso va aparte, a densidad de pantalla.
const START_SAMPLE_PIXELS = 36_000;
const MIN_SAMPLE_PIXELS = 24_000;
const MAX_SAMPLE_PIXELS = 520_000;
const GLOW_PIXELS = 900_000;
const TAU = Math.PI * 2;

const clamp = value => Math.max(0, Math.min(1, value));
const mix = (a, b, t) => a + (b - a) * t;
const ease = value => {
  const t = clamp(value);
  return t * t * (3 - 2 * t);
};

function bump(distance) {
  const falloff = 1 + distance * distance;
  return 1 / (falloff * falloff);
}

const stops = [0, .14, .29, .41, .51, .59, .69, .78, .89, .96, 1];

const LUT_SIZE = 1024;

function makePalette(colors, cool, warm, spark) {
  const ramp = new Float32Array(LUT_SIZE * 3);
  for (let index = 0, stop = 0; index < LUT_SIZE; index++) {
    const value = index / (LUT_SIZE - 1);
    while (value > stops[stop + 1]) stop++;
    const ratio = (value - stops[stop]) / (stops[stop + 1] - stops[stop]);
    for (let channel = 0; channel < 3; channel++) {
      ramp[index * 3 + channel] = mix(colors[stop][channel], colors[stop + 1][channel], ratio);
    }
  }
  return { ramp, cool, warm, spark };
}

const palettes = {
  aurora: makePalette([
    [15, 13, 34], [26, 24, 66], [52, 51, 116], [96, 112, 181], [156, 210, 225],
    [77, 155, 180], [52, 61, 125], [110, 71, 149], [222, 143, 176], [240, 195, 166], [239, 225, 203],
  ], [77, 157, 255], [250, 135, 225], '#e7eeff'),
  ocean: makePalette([
    [6, 19, 29], [12, 31, 57], [21, 59, 108], [46, 106, 173], [141, 224, 244],
    [46, 164, 195], [24, 71, 118], [41, 122, 169], [81, 206, 191], [170, 233, 206], [222, 248, 225],
  ], [59, 140, 255], [103, 255, 230], '#d5fcff'),
  sunset: makePalette([
    [25, 11, 32], [55, 20, 56], [101, 39, 95], [155, 66, 126], [255, 193, 155],
    [225, 116, 104], [113, 40, 83], [181, 64, 121], [240, 139, 123], [254, 198, 121], [255, 232, 184],
  ], [235, 86, 181], [255, 174, 103], '#fff1d8'),
};

const rampIndex = value => Math.round(clamp(value) * (LUT_SIZE - 1)) * 3;

function seedNoise(index) {
  let value = Math.imul(index + 1, 0x9e3779b1);
  value ^= value >>> 13;
  return ((Math.imul(value, 0x85ebca6b) ^ (value >>> 16)) >>> 0) / 4294967296;
}

const particles = Array.from({ length: 34 }, (_, index) => {
  const seed = index * 5;
  return {
    x: .025 + seedNoise(seed) * .95,
    lag: seedNoise(seed + 1) * .17,
    drift: (seedNoise(seed + 2) - .5) * .09,
    phase: seedNoise(seed + 3) * TAU,
    radius: .35 + seedNoise(seed + 4) ** 2 * 1.1,
  };
});

function allocate(context, canvas, element, maxPixels) {
  const scale = bufferScale(element.clientWidth, element.clientHeight, maxPixels, 1.25);
  const width = Math.max(1, Math.round(element.clientWidth * scale));
  const height = Math.max(1, Math.round(element.clientHeight * scale));
  canvas.width = width;
  canvas.height = height;
  return {
    width, height, scale,
    image: context.createImageData(width, height),
    grain: Float32Array.from({ length: width * height }, (_, index) => (seedNoise(index) - .5) * 3.2),
    edge: new Float32Array(width),
  };
}

function samplePulse(pulse, origin) {
  const flight = pulse - CHARGE_DURATION;
  const progress = clamp(flight / TRAVEL_DURATION);
  const travel = 1 - (1 - progress) ** 2.35;
  const intake = ease(pulse / CHARGE_DURATION);
  const charge = intake * (1 - ease(flight / .20));
  const strength = ease(flight / .048) * (1.60 - .62 * travel) * (1 - ease((progress - .70) / .30));
  const dimming = .28 * intake * (1 - ease((progress - .78) / .22));
  const frontY = mix(1.045, -.113, travel);
  const curl = .037 + .175 * Math.sin(Math.PI * travel);
  const lean = (origin - .5) * .24;
  const waviness = .024 * Math.sin(progress * Math.PI);

  return {
    origin, progress, charge, strength, dimming, active: pulse < PULSE_DURATION,
    frontAt(x) {
      const dx = x - origin;
      return frontY + dx * dx * curl * 1.8 + dx * lean
        + Math.sin(x * 7.5 - progress * 4) * waviness;
    },
  };
}

function render(context, surface, time, pulse, palette) {
  const { width, height, image, grain, edge } = surface;
  const { origin, charge, strength, dimming, active, progress } = pulse;
  const { ramp, cool, warm, spark } = palette;
  const pixels = image.data;
  const drift = time * .32;
  const chargeWidth = mix(6.8, 3.2, charge);
  const chargeHeight = mix(12, 4.8, charge);

  for (let col = 0; col < width; col++) {
    edge[col] = pulse.frontAt((col + .5) / width);
  }

  for (let row = 0; row < height; row++) {
    const y = (row + .5) / height;
    const rowFlow = Math.sin(y * 4.7 + drift * .8);
    const chargeY = charge * bump((y - .985) * chargeHeight);
    const hotChargeY = charge * charge * bump((y - .995) * 24);

    for (let col = 0; col < width; col++) {
      const x = (col + .5) / width;
      const distance = y - edge[col];
      const pooledLight = active ? chargeY * bump((x - origin) * chargeWidth) : 0;
      const hotCharge = active ? hotChargeY * bump((x - origin) * 7.2) : 0;
      const lens = active ? bump(distance * 17) * strength : 0;
      const bend = distance * lens * 2 - lens * .042 + pooledLight * .051;
      const u = x + (x - origin) * (lens * .22 - pooledLight * .12);
      const v = y + bend;
      const fold = Math.sin(v * 5.6 + u * 2.8 + drift * .75);
      const twist = Math.sin(u * 4.65 - v * 6.1 - drift * .88);
      const detail = Math.sin(u * 9 + v * 11.7 + fold * 1.15 + drift);
      const field = .51 + .34 * Math.sin(u * 4.28 + v * 4.85 + fold * 1.08 + twist * .68)
        + .10 * twist + .05 * rowFlow;
      const sheen = bump((field - (.49 + .058 * detail)) * 14) * (.45 + detail * .30);
      const color = field + sheen * .13;
      const aberration = lens * .051;
      const red = ramp[rampIndex(color + aberration)];
      const green = ramp[rampIndex(color) + 1];
      const blue = ramp[rampIndex(color - aberration) + 2];
      const rim = active ? bump(distance * 78) * strength : 0;
      const fringe = active ? bump((distance + .024) * 48) * strength : 0;
      const bloom = active ? bump(distance * 8.2) * strength : 0;
      const glow = lens * .49 + fringe * .24 + bloom * .43 + pooledLight * 1.12;
      const shine = 1 - dimming * (1 - ease((distance + .042) * 15));
      const light = shine * (1 - .30 * ((x - .5) ** 2 + (y - .5) ** 2));
      const index = row * width + col;
      const texture = grain[index];
      const offset = index * 4;
      const specular = rim * 138 + hotCharge * 133;
      pixels[offset] = red * light + specular + glow * mix(cool[0], warm[0], x) + texture;
      pixels[offset + 1] = green * light + specular + glow * mix(cool[1], warm[1], x) + texture;
      pixels[offset + 2] = blue * light + specular + glow * mix(cool[2], warm[2], x) + texture;
      pixels[offset + 3] = 255;
    }
  }

  context.putImageData(image, 0, 0);
  if (!active || strength < .01) return;

  context.fillStyle = spark;
  for (const particle of particles) {
    const x = clamp(particle.x + particle.drift * progress);
    const wave = edge[Math.min(width - 1, Math.floor(x * width))];
    const y = wave + particle.lag - progress * .08;
    const flicker = .54 + .46 * Math.sin(progress * 16 + particle.phase);
    context.globalAlpha = clamp(strength * flicker * .64);
    context.beginPath();
    context.arc(x * width, y * height, particle.radius * width / 300, 0, TAU);
    context.fill();
  }
  context.globalAlpha = 1;
}

export function mountDistortionWave(host, initialPalette, initialPaused) {
  const card = host.parentElement;
  const canvas = host.querySelector('.profile__waves-canvas');
  const context = canvas.getContext('2d', { desynchronized: true });
  if (!context) return null;

  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const glow = createEdgeGlow(host.querySelector('.profile__waves-glow'), card);
  let surface;
  const budget = createPixelBudget({
    initial: START_SAMPLE_PIXELS, min: MIN_SAMPLE_PIXELS, max: MAX_SAMPLE_PIXELS, targetMs: 8,
  });
  let palette = palettes[initialPalette] || palettes.aurora;
  let frame = 0;
  let last = 0;
  let time = 0;
  let pulse = 0;
  let paused = initialPaused;
  let visible = typeof IntersectionObserver !== 'function';
  let destroyed = false;

  function draw() {
    const state = samplePulse(pulse, .5);
    render(context, surface, time, state, palette);
    glow?.draw(state, palette);
  }

  function tick(now) {
    const interval = pulse < PULSE_DURATION ? PULSE_FRAME_INTERVAL : REST_FRAME_INTERVAL;
    const elapsed = now - last;
    if (elapsed + .25 >= interval) {
      last = now;
      const step = Math.min(elapsed, interval * 2) / 1000;
      time += step;
      pulse = (pulse + step) % PULSE_PERIOD;
      const start = performance.now();
      render(context, surface, time, samplePulse(pulse, .5), palette);
      const cost = performance.now() - start;
      glow?.draw(samplePulse(pulse, .5), palette);
      if (budget.sample(cost, surface.width * surface.height)) {
        resize();
        return;
      }
    }
    frame = requestAnimationFrame(tick);
  }

  function sync() {
    cancelAnimationFrame(frame);
    if (destroyed || !visible || document.hidden || !surface) return;
    if (motion.matches) pulse = PULSE_DURATION;
    draw();
    last = performance.now();
    if (!paused && !motion.matches) frame = requestAnimationFrame(tick);
  }

  function resize() {
    if (!card.clientWidth || !card.clientHeight) {
      surface = undefined;
    } else {
      surface = allocate(context, canvas, card, budget.pixels);
      glow?.resize(bufferScale(card.clientWidth, card.clientHeight, GLOW_PIXELS, 1.5));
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
  sizes?.observe(card);
  intersection?.observe(card);
  window.addEventListener('resize', resize);
  motion.addEventListener?.('change', sync);
  document.addEventListener('visibilitychange', sync);
  resize();

  return {
    play() {
      if (destroyed || motion.matches) return;
      pulse = 0;
      sync();
    },
    setPalette(name) {
      if (destroyed || !Object.hasOwn(palettes, name)) return;
      if (palette === palettes[name]) return;
      palette = palettes[name];
      sync();
    },
    setPaused(value) {
      if (paused === value) return;
      paused = value;
      sync();
    },
    destroy() {
      destroyed = true;
      cancelAnimationFrame(frame);
      sizes?.disconnect();
      intersection?.disconnect();
      window.removeEventListener('resize', resize);
      motion.removeEventListener?.('change', sync);
      document.removeEventListener('visibilitychange', sync);
    },
  };
}
