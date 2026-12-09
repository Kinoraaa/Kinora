import { clamp, createField, smooth } from './field.js';
import { DEFAULT_THERMAL_PALETTE, thermalPalettes } from './palettes.js';
import { bufferScale } from '../quality.js';

const BASE_TEMPERATURE = .164;
const COLOR_STEPS = 96;
const FRAME_INTERVAL = 1000 / 20;
// Capas nítidas (puntos y borde fino) a la densidad de la pantalla; los halos
// desenfocados se calculan en un buffer a la mitad: el blur es lo caro y a baja
// resolución se ve igual.
const MAX_BUFFER_PIXELS = 1_600_000;
const GLOW_SCALE = .5;

function makePalette({ stops, glow }) {
  const points = stops.map(([stop, hex]) => [stop, [1, 3, 5].map(i => Number.parseInt(hex.slice(i, i + 2), 16))]);
  const colors = Array.from({ length: 256 }, (_, index) => {
    const heat = index / 255;
    const upper = Math.max(1, points.findIndex(([stop]) => heat <= stop));
    const [from, rgb] = points[upper - 1];
    const [to, next] = points[upper];
    const fraction = (heat - from) / (to - from);
    return rgb.map((channel, i) => Math.round(channel + (next[i] - channel) * fraction)).join(',');
  });
  const dots = Array.from({ length: COLOR_STEPS }, (_, step) => {
    const heat = BASE_TEMPERATURE + (1 - BASE_TEMPERATURE) * step / (COLOR_STEPS - 1);
    return `rgb(${colors[Math.round(heat * 255)]})`;
  });
  return { colors, dots, glow };
}

const palettes = new Map(thermalPalettes.map(palette => [palette.id, makePalette(palette)]));

function makeBuffer(width, height) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  return { canvas, ctx };
}

function halftoneGrid(width, height, spacing) {
  const angle = Math.PI / 8;
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const extent = Math.ceil(Math.hypot(width, height) / (2 * spacing));
  const points = [];

  for (let row = -extent - 2; row <= extent + 2; row++) {
    const across = row * spacing * Math.sqrt(3) / 2;
    const offset = row % 2 ? spacing / 2 : 0;
    for (let column = -extent; column <= extent; column++) {
      const along = column * spacing + offset;
      const x = width / 2 + along * cos - across * sin;
      const y = height / 2 + along * sin + across * cos;
      if (x < -spacing / 2 || x > width + spacing / 2 || y < -spacing / 2 || y > height + spacing / 2) continue;
      points.push({ x, y, u: clamp(x / width), v: clamp(y / height) });
    }
  }
  return points;
}

function outline(width, height, radius) {
  const points = [];
  const corners = [[width - radius, radius], [width - radius, height - radius],
    [radius, height - radius], [radius, radius]];

  corners.forEach(([x, y], index) => {
    const start = (index - 1) * Math.PI / 2;
    for (let step = 0; step <= 8; step++) {
      const angle = start + step * Math.PI / 16;
      points.push([x + Math.cos(angle) * (radius - .65), y + Math.sin(angle) * (radius - .65)]);
    }
    const [nextX, nextY] = corners[(index + 1) % 4];
    const span = Math.hypot(nextX - x, nextY - y);
    const end = points.at(-1);
    const divisions = Math.ceil(span / 6);
    for (let step = 1; step < divisions; step++) {
      points.push([end[0] + (nextX - x) * step / divisions, end[1] + (nextY - y) * step / divisions]);
    }
  });
  return points.map(([x, y], index) => {
    const [nextX, nextY] = points[(index + 1) % points.length];
    const path = new Path2D();
    path.moveTo(x, y);
    path.lineTo(nextX, nextY);
    return { path, u: (x + nextX) / (2 * width), v: (y + nextY) / (2 * height), glare: 0, rgb: '' };
  });
}

export function mountThermalCard(host, initialOptions) {
  if (typeof Path2D !== 'function') return null;
  const surface = host.querySelector('.profile__thermal-surface');
  const rim = host.querySelector('.profile__thermal-rim');
  const ctx = surface.getContext('2d');
  const rimCtx = rim.getContext('2d');
  if (!ctx || !rimCtx) return null;

  const field = createField();
  const edge = makeBuffer(1, 1);
  const halo = makeBuffer(1, 1);
  const glow = makeBuffer(1, 1);
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const events = new AbortController();
  if (!edge.ctx || !halo.ctx || !glow.ctx) return null;
  const listenerOptions = { signal: events.signal };
  let width = 0, height = 0, density = 1, glowDensity = 1;
  let dotSpacing = 0;
  let dotGrid = [];
  let perimeter = [];
  let time = 0;
  let last = 0;
  let frame = 0;
  let inView = typeof IntersectionObserver !== 'function';
  let paused = initialOptions.paused;
  let palette = palettes.get(initialOptions.palette) ?? palettes.get(DEFAULT_THERMAL_PALETTE);

  function paint() {
    if (!width || !height) return;
    field.update(time);
    const groups = new Array(COLOR_STEPS);
    const bloom = new Path2D();
    for (const { x, y, u, v } of dotGrid) {
      const heat = field.sample(u, v);
      if (heat <= BASE_TEMPERATURE) continue;
      const level = (heat - BASE_TEMPERATURE) / (1 - BASE_TEMPERATURE);
      const radius = dotSpacing * .48 * level ** .69;
      if (radius < .17) continue;
      const bucket = Math.round(level * (COLOR_STEPS - 1));
      const path = groups[bucket] ??= new Path2D();
      path.moveTo(x + radius, y);
      path.arc(x, y, radius, 0, 2 * Math.PI);
      if (heat <= .83) continue;
      const halo = radius * smooth(.83, 1, heat);
      bloom.moveTo(x + halo, y);
      bloom.arc(x, y, halo, 0, 2 * Math.PI);
    }
    const soft = halo.ctx;
    soft.clearRect(0, 0, width, height);
    soft.filter = `blur(${6 * glowDensity}px)`;
    soft.fillStyle = palette.glow;
    soft.fill(bloom);
    soft.filter = 'none';
    ctx.clearRect(0, 0, width, height);
    ctx.drawImage(halo.canvas, 0, 0, width, height);
    groups.forEach((path, index) => {
      ctx.fillStyle = palette.dots[index];
      ctx.fill(path);
    });
    paintRim();
  }

  function paintRim() {
    const pen = edge.ctx;
    pen.clearRect(0, 0, width, height);

    for (const segment of perimeter) {
      const { u, v } = segment;
      const heat = .58 * field.sample(u, v) + .42 * field.sample(u * .88 + .06, v * .88 + .06);
      segment.glare = smooth(.32, .89, heat);
      if (segment.glare < .012) continue;
      segment.rgb = palette.colors[Math.round((heat * .83 + .17) * 255)];
      pen.lineWidth = 2 + segment.glare * 11;
      pen.strokeStyle = `rgba(${segment.rgb},${segment.glare * .67})`;
      pen.stroke(segment.path);
    }

    const blur = glow.ctx;
    const { width: glowWidth, height: glowHeight } = glow.canvas;
    blur.clearRect(0, 0, glowWidth, glowHeight);
    blur.filter = `blur(${14 * glowDensity}px)`;
    blur.globalAlpha = .90;
    blur.drawImage(edge.canvas, 0, 0, glowWidth, glowHeight);
    blur.filter = `blur(${3.8 * glowDensity}px)`;
    blur.globalAlpha = 1;
    blur.drawImage(edge.canvas, 0, 0, glowWidth, glowHeight);
    blur.filter = 'none';
    rimCtx.clearRect(0, 0, width, height);
    rimCtx.drawImage(glow.canvas, 0, 0, width, height);
    for (const { glare, rgb, path } of perimeter) {
      if (glare < .012) continue;
      rimCtx.lineWidth = .8 + glare * 1.55;
      rimCtx.strokeStyle = `rgba(${rgb},${glare})`;
      rimCtx.stroke(path);
    }
  }

  function sync() {
    cancelAnimationFrame(frame);
    frame = 0;
    if (!paused && !motion.matches && inView && !document.hidden && width && height) {
      last = performance.now();
      frame = requestAnimationFrame(tick);
    }
  }

  function tick(now) {
    const elapsed = now - last;
    if (elapsed + .25 >= FRAME_INTERVAL) {
      last = now;
      time += Math.min(elapsed, 100) / 1000;
      paint();
    }
    frame = requestAnimationFrame(tick);
  }

  function resize() {
    width = host.clientWidth;
    height = host.clientHeight;
    if (!width || !height) {
      sync();
      return;
    }
    const radius = Math.min(width / 2, height / 2, parseFloat(getComputedStyle(host).borderTopLeftRadius) || 22);
    density = bufferScale(width, height, MAX_BUFFER_PIXELS, 2);
    glowDensity = Math.min(1, density) * GLOW_SCALE;
    surface.width = rim.width = Math.max(1, Math.round(width * density));
    surface.height = rim.height = Math.max(1, Math.round(height * density));
    edge.canvas.width = halo.canvas.width = glow.canvas.width = Math.max(1, Math.round(width * glowDensity));
    edge.canvas.height = halo.canvas.height = glow.canvas.height = Math.max(1, Math.round(height * glowDensity));
    ctx.setTransform(density, 0, 0, density, 0, 0);
    halo.ctx.setTransform(glowDensity, 0, 0, glowDensity, 0, 0);
    dotSpacing = Math.max(3.5, Math.sqrt(width * height / 8600));
    dotGrid = halftoneGrid(width, height, dotSpacing);

    rimCtx.setTransform(density, 0, 0, density, 0, 0);
    edge.ctx.setTransform(glowDensity, 0, 0, glowDensity, 0, 0);
    rimCtx.lineCap = 'round';
    edge.ctx.lineCap = 'round';
    perimeter = outline(width, height, radius);
    paint();
    sync();
  }

  const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(resize) : null;
  const visibility = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(([entry]) => {
        inView = entry.isIntersecting;
        sync();
      })
    : null;
  sizes?.observe(host);
  visibility?.observe(host);
  if (!sizes) window.addEventListener('resize', resize, listenerOptions);
  motion.addEventListener?.('change', sync, listenerOptions);
  document.addEventListener('visibilitychange', sync, listenerOptions);
  resize();

  return {
    setOptions({ palette: id, paused: nextPaused }) {
      const next = palettes.get(id);
      if (next && next !== palette) {
        palette = next;
        paint();
      }
      if (paused !== nextPaused) {
        paused = nextPaused;
        sync();
      }
    },
    destroy() {
      cancelAnimationFrame(frame);
      events.abort();
      sizes?.disconnect();
      visibility?.disconnect();
    },
  };
}
