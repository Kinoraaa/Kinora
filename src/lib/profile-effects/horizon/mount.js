import { createCanvasRenderer } from './canvas2d.js';
import { createWebGLRenderer } from './webgl.js';
import { bufferScale } from '../quality.js';

const MAX_PIXELS = 1_800_000;
const MAX_FLOWERS = 144;
const FLOWER_INTERVAL = 280;
const clamp = value => Math.min(1, Math.max(0, value));
const moves = { ArrowLeft: [-.09, 0], ArrowRight: [.09, 0], ArrowUp: [0, .09], ArrowDown: [0, -.09] };
const interactive = 'button, a, input, select, textarea, summary, [role="button"]';

export function mountHorizon(host, plantButton, clearButton) {
  const book = host.parentElement;
  const handlers = new AbortController();
  const on = { signal: handlers.signal };
  const field = [[.72, .56, .18, .38]];
  const cursor = { x: .68, y: .56 };
  let renderer;
  let canvas;
  let rendered = 0;
  let rebuild = true;
  let frame = 0;
  let previous;
  let touch;
  let lastFlower = -Infinity;

  function updateControls() {
    plantButton.disabled = !renderer;
    clearButton.disabled = !renderer || !field.length;
  }

  function addCanvas() {
    canvas = document.createElement('canvas');
    host.replaceChildren(canvas);
    return canvas;
  }

  function fallback() {
    renderer?.destroy();
    renderer = createCanvasRenderer(addCanvas());
    host.dataset.renderer = renderer ? 'canvas' : 'none';
    rebuild = true;
    updateControls();
  }

  function render() {
    frame = 0;
    const { clientWidth, clientHeight } = host;
    if (!renderer || !clientWidth || !clientHeight || document.hidden) return;
    const scale = bufferScale(clientWidth, clientHeight, MAX_PIXELS, 1.5);
    const width = Math.max(1, Math.round(clientWidth * scale));
    const height = Math.max(1, Math.round(clientHeight * scale));
    try {
      if (rebuild || canvas.width !== width || canvas.height !== height) {
        if (canvas.width !== width || canvas.height !== height || !host.hasAttribute('data-painted')) {
          renderer.resize(width, height);
        }
        renderer.clear();
        rendered = 0;
        rebuild = false;
      }
      renderer.paint(field.slice(rendered));
      rendered = field.length;
      host.dataset.painted = '';
    } catch {
      delete host.dataset.painted;
      if (host.dataset.renderer !== 'webgl') {
        renderer = null;
        host.replaceChildren();
        updateControls();
        return;
      }
      fallback();
      schedule();
    }
  }

  function schedule() {
    if (renderer && !frame && !document.hidden) frame = requestAnimationFrame(render);
  }

  function plant({ x, y }, force = false) {
    if (!renderer) return;
    const now = performance.now();
    if (!force && now - lastFlower < FLOWER_INTERVAL) return;
    lastFlower = now;
    field.push([x, y, Math.random(), Math.random()]);
    if (field.length > MAX_FLOWERS) {
      field.splice(0, 24);
      rebuild = true;
    }
    updateControls();
    schedule();
  }

  function resetStroke() { previous = undefined; }

  function follow(event) {
    const rect = host.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const point = {
      x: clamp((event.clientX - rect.left) / rect.width),
      y: 1 - clamp((event.clientY - rect.top) / rect.height),
    };
    if (previous?.x === point.x && previous?.y === point.y) return;
    previous = point;
    plant(point);
  }

  try {
    renderer = createWebGLRenderer(addCanvas());
  } catch {
    renderer = null;
  }
  if (renderer) {
    host.dataset.renderer = 'webgl';
    canvas.addEventListener('webglcontextlost', event => {
      event.preventDefault();
      delete host.dataset.painted;
      fallback();
      schedule();
    }, { ...on, once: true });
  } else {
    fallback();
  }

  book.addEventListener('pointermove', event => {
    if (event.target.closest(interactive)) return;
    if (event.pointerType === 'touch') {
      if (event.pointerId !== touch?.id || Math.hypot(event.clientX - touch.x, event.clientY - touch.y) < 7) return;
      touch.moved = true;
    } else if (event.buttons) {
      return;
    }
    follow(event);
  }, on);
  book.addEventListener('pointerdown', event => {
    if (event.target.closest(interactive) || event.button !== 0) return;
    if (event.pointerType === 'touch') {
      touch = { id: event.pointerId, x: event.clientX, y: event.clientY, moved: false };
    } else {
      resetStroke();
      follow(event);
    }
  }, on);
  book.addEventListener('pointerup', event => {
    if (event.pointerId !== touch?.id) return;
    if (!touch.moved && !event.target.closest(interactive)) {
      resetStroke();
      follow(event);
    }
    touch = undefined;
  }, on);
  book.addEventListener('pointercancel', () => { touch = undefined; resetStroke(); }, on);
  book.addEventListener('pointerleave', resetStroke, on);
  plantButton.addEventListener('click', () => plant(cursor, true), on);
  plantButton.addEventListener('keydown', event => {
    if (!Object.hasOwn(moves, event.key)) return;
    event.preventDefault();
    const [x, y] = moves[event.key];
    cursor.x = clamp(cursor.x + x);
    cursor.y = clamp(cursor.y + y);
    plant(cursor);
  }, on);
  clearButton.addEventListener('click', () => {
    field.length = 0;
    rebuild = true;
    resetStroke();
    lastFlower = -Infinity;
    updateControls();
    schedule();
  }, on);
  document.addEventListener('visibilitychange', schedule, on);

  const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : null;
  sizes?.observe(host);
  if (!sizes) window.addEventListener('resize', schedule, on);
  updateControls();
  schedule();

  return () => {
    handlers.abort();
    cancelAnimationFrame(frame);
    sizes?.disconnect();
    renderer?.destroy();
    host.replaceChildren();
  };
}
