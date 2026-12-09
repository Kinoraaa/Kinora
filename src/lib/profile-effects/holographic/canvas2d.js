import { createFoilTexture, finishes } from './foil.js';
import { createLighting } from './lighting.js';
import { DEFAULT_HOLOGRAPHIC_FINISH } from './presets.js';
import { bufferScale, createPixelBudget } from '../quality.js';

const clamp = value => Math.max(0, Math.min(1, value));
const MAX_TILT = 16;
const PANEL_TILT = .45;
const FRAME_INTERVAL = 1000 / 30;
const MAX_PIXELS = 1_600_000;
// Mapas de luz (cálculo por píxel en JS): antes 152 px de lado fijos.
const LIGHT_START = 14_000;
const LIGHT_MIN = 9_000;
const LIGHT_MAX = 160_000;
const keys = { ArrowLeft: [-.14, 0], ArrowRight: [.14, 0], ArrowUp: [0, -.14], ArrowDown: [0, .14] };

export function mountHolographicCard(host, initialFinish) {
  const card = host.closest('.profile__dialog');
  const control = card.querySelector('.profile__foil-control');
  const canvas = host.querySelector('canvas');
  const ctx = canvas?.getContext('2d');
  if (!ctx) return null;

  const textures = new Map();
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const events = new AbortController();
  const options = { signal: events.signal };
  const home = { x: .5, y: .5, active: 0 };
  const current = { ...home };
  const target = { ...home };
  let finish = DEFAULT_HOLOGRAPHIC_FINISH;
  let lighting;
  let frame = 0;
  const lightBudget = createPixelBudget({ initial: LIGHT_START, min: LIGHT_MIN, max: LIGHT_MAX, targetMs: 6, samples: 12 });
  let previous = 0;
  let visible = typeof IntersectionObserver !== 'function';
  let touch;
  let dragged = false;
  let reverse = false;

  function queue() {
    if (!frame && visible && !document.hidden) frame = requestAnimationFrame(paint);
  }

  function sync() {
    if (visible && !document.hidden) queue();
    else {
      cancelAnimationFrame(frame);
      frame = 0;
      previous = 0;
    }
  }

  function paint(now) {
    frame = 0;
    if (previous && now - previous < FRAME_INTERVAL - .25) {
      queue();
      return;
    }
    const dt = previous ? Math.min(now - previous, 50) : 16;
    const ease = motion.matches ? 1 : 1 - Math.exp(-dt / 51);
    previous = now;
    let moving = false;
    for (const key of ['x', 'y', 'active']) {
      const change = target[key] - current[key];
      if (Math.abs(change) > .002 && ease < 1) {
        current[key] += change * ease;
        moving = true;
      } else current[key] = target[key];
    }
    if (moving) queue();
    else previous = 0;

    const { x, y, active } = current;
    const pitch = (.5 - y) * active * 2 * MAX_TILT;
    const yaw = (x - .5) * active * 2 * MAX_TILT;
    card.style.setProperty('--holo-tilt-x', `${motion.matches ? 0 : pitch * PANEL_TILT}deg`);
    card.style.setProperty('--holo-tilt-y', `${motion.matches ? 0 : yaw * PANEL_TILT}deg`);
    if (!lighting) return;

    const { width, height } = canvas;
    const material = finishes[finish];
    // A soft angle from the display lighting reveals the foil even at rest.
    const rest = 1 - active;
    const lightStart = performance.now();
    const foilStrength = lighting.update(pitch * Math.PI / 180 + .083 * rest, yaw * Math.PI / 180 - .115 * rest, material);
    if (moving && lightBudget.sample(performance.now() - lightStart, lighting.pixels)) {
      lighting = createLighting(width, height, lightBudget.pixels);
      queue();
    }
    ctx.clearRect(0, 0, width, height);
    ctx.imageSmoothingQuality = 'high';
    if (foilStrength > .002) {
      const { base, detail } = textures.get(finish);
      const slideX = x * (finish === 'vmax' ? .43 : 1);
      ctx.globalCompositeOperation = 'source-over';
      ctx.drawImage(base, width * (-.045 - .21 * slideX), height * (-.05 - .19 * y), width * 1.31, height * 1.29);
      ctx.globalCompositeOperation = material.motif ? 'exclusion' : 'screen';
      ctx.drawImage(detail, width * (-.32 + .26 * x), height * (-.27 + .22 * y), width * 1.38, height * 1.33);
      ctx.globalCompositeOperation = 'source-atop';
      ctx.globalAlpha = material.motif ? .86 : .49;
      ctx.drawImage(lighting.foil, 0, 0, width, height);
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = 'destination-in';
      ctx.drawImage(lighting.foil, 0, 0, width, height);
    }
    ctx.globalCompositeOperation = 'screen';
    ctx.globalAlpha = .65 - .10 * foilStrength;
    ctx.drawImage(lighting.metal, 0, 0, width, height);
    ctx.globalAlpha = 1;
  }

  function setFinish(next) {
    if (!Object.hasOwn(finishes, next)) return;
    if (textures.has(next)) {
      const cached = textures.get(next);
      textures.delete(next);
      textures.set(next, cached);
    } else {
      const { colors, pattern, detail } = finishes[next];
      textures.set(next, {
        base: createFoilTexture({ colors, pattern }),
        detail: createFoilTexture({ colors, pattern: detail }, true),
      });
      if (textures.size > 3) textures.delete(textures.keys().next().value);
    }
    finish = next;
    host.style.setProperty('--foil-brush-direction', `${finishes[next].brush * 180 / Math.PI + 180}deg`);
    queue();
  }

  function reset() {
    Object.assign(target, home);
    queue();
  }

  function follow(event) {
    if (event.pointerType === 'touch') {
      if (event.pointerId !== touch?.id) return;
      const dx = event.clientX - touch.x;
      const dy = event.clientY - touch.y;
      dragged ||= Math.hypot(dx, dy) > 5;
      target.x = clamp(touch.tiltX + dx / 180);
      target.y = clamp(touch.tiltY + dy / 180);
    } else {
      // Offset coordinates stay stable while the card itself tilts.
      const parent = card.offsetParent;
      const bounds = parent?.getBoundingClientRect();
      target.x = clamp((event.clientX - (bounds?.left ?? 0) - card.offsetLeft) / card.offsetWidth);
      target.y = clamp((event.clientY - (bounds?.top ?? 0) - card.offsetTop) / card.offsetHeight);
    }
    target.active = 1;
    queue();
  }

  card.addEventListener('pointerenter', follow, options);
  card.addEventListener('pointermove', follow, options);
  card.addEventListener('pointerleave', event => {
    if (event.pointerType !== 'touch') reset();
  }, options);
  control.addEventListener('pointerdown', event => {
    dragged = false;
    if (event.pointerType !== 'touch' || touch) return;
    touch = { id: event.pointerId, x: event.clientX, y: event.clientY, tiltX: current.x, tiltY: current.y };
    control.setPointerCapture?.(event.pointerId);
  }, options);
  control.addEventListener('lostpointercapture', event => {
    if (event.pointerId !== touch?.id) return;
    touch = undefined;
    reset();
  }, options);
  control.addEventListener('pointercancel', () => {
    touch = undefined;
    reset();
  }, options);
  control.addEventListener('click', event => {
    if (event.detail && dragged) return;
    reverse = !reverse;
    Object.assign(target, reverse ? { x: .84, y: .18, active: 1 } : { x: .16, y: .82, active: 1 });
    queue();
  }, options);
  control.addEventListener('keydown', event => {
    if (!Object.hasOwn(keys, event.key)) return;
    event.preventDefault();
    const [x, y] = keys[event.key];
    target.x = clamp((target.active ? target.x : .5) + x);
    target.y = clamp((target.active ? target.y : .5) + y);
    target.active = 1;
    queue();
  }, options);
  control.addEventListener('blur', reset, options);
  motion.addEventListener?.('change', queue, options);
  document.addEventListener('visibilitychange', sync, options);

  function resize() {
    const { clientWidth: width, clientHeight: height } = host;
    if (!width || !height) return;
    const density = bufferScale(width, height, MAX_PIXELS, 2);
    canvas.width = Math.max(1, Math.round(width * density));
    canvas.height = Math.max(1, Math.round(height * density));
    lighting = createLighting(canvas.width, canvas.height, lightBudget.pixels);
    queue();
  }

  const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(resize) : null;
  const intersection = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; sync(); })
    : null;
  sizes?.observe(host);
  intersection?.observe(card);
  if (!sizes) window.addEventListener('resize', resize, options);
  setFinish(Object.hasOwn(finishes, initialFinish) ? initialFinish : DEFAULT_HOLOGRAPHIC_FINISH);
  resize();

  return {
    setFinish,
    destroy() {
      events.abort();
      sizes?.disconnect();
      intersection?.disconnect();
      cancelAnimationFrame(frame);
      card.style.removeProperty('--holo-tilt-x');
      card.style.removeProperty('--holo-tilt-y');
      textures.clear();
    },
  };
}
