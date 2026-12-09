import {
  CELL_HEIGHT, CELL_WIDTH, GLYPHS, hash, paintChangingGlyphs, paintCipherLayer, samplePanel, setupGlyphContext,
} from './cipher.js';
import { createWavefront } from './wavefront.js';
import { bufferScale } from '../quality.js';

const FRAME_INTERVAL = 1000 / 30;
const GLYPH_INTERVAL = 150;
const MAX_CANVAS_PIXELS = 1_600_000;
const HEX_COLOR = /^#[0-9a-f]{6}$/i;
const BOOT_MS = 1150;
const SCAN_EVERY_MS = 6800;
const SCAN_MS = 1500;
const RAIN_DENSITY = .085;
const MONO = '"Cascadia Mono", Consolas, "Courier New", monospace';
const RAIN = GLYPHS[2];
const random = (min, max) => min + Math.random() * (max - min);

function newDrop(columns, rows, initial) {
  return {
    col: Math.floor(Math.random() * columns),
    y: initial ? random(-rows, rows) : random(-24, -2),
    speed: random(7, 21),
    length: Math.round(random(6, 19)),
  };
}

function hexOf(value) {
  return Math.floor(value * 0xffffff).toString(16).padStart(6, '0').toUpperCase();
}

export function mountDecryptReveal(canvas, options) {
  const panel = canvas.parentElement;
  const context = canvas.getContext('2d');
  const buffer = document.createElement('canvas');
  const sample = buffer.getContext('2d', { willReadFrequently: true });
  if (!context || !sample) return null;

  const layer = document.createElement('canvas');
  const glyphs = document.createElement('canvas');
  const glyphContext = glyphs.getContext('2d');
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const events = new AbortController();
  const pointer = { x: 0, y: 0, amount: 0 };
  let target = 0;
  let rect;
  let scene;
  let wavefront;
  let { color, cursorGlow, revealed, handle = '' } = options;
  let needsRefresh = true;
  let dirty = true;
  let density = 1;
  let frame = 0;
  let last = 0;
  let paintedTick = -1;
  let visible = typeof IntersectionObserver !== 'function';
  let keyboard = false;
  let bootAt = 0;
  let drops = [];
  let glitch = null;
  let nextGlitch = 0;

  function stop() {
    cancelAnimationFrame(frame);
    frame = 0;
    last = 0;
  }

  function live() {
    return visible && !document.hidden && !revealed && !keyboard;
  }

  function wake() {
    if (!frame && live()) frame = requestAnimationFrame(paint);
  }

  function seedRain() {
    const columns = Math.ceil(scene.width / CELL_WIDTH);
    const rows = Math.ceil(scene.height / CELL_HEIGHT);
    const count = Math.max(6, Math.round(columns * RAIN_DENSITY));
    drops = Array.from({ length: count }, () => newDrop(columns, rows, true));
  }

  /** Lluvia digital: columnas de katakana que caen con la cabeza casi blanca. */
  function drawRain(dt, now) {
    const columns = Math.ceil(scene.width / CELL_WIDTH);
    const rows = Math.ceil(scene.height / CELL_HEIGHT);
    const step = Math.floor(now / 90);
    setupGlyphContext(context, density, density);
    for (const drop of drops) {
      drop.y += drop.speed * dt / 1000;
      if (drop.y - drop.length > rows) Object.assign(drop, newDrop(columns, rows, false));
      const head = Math.floor(drop.y);
      const x = (drop.col + .5) * CELL_WIDTH;
      for (let k = 0; k < drop.length; k++) {
        const row = head - k;
        if (row < 0 || row >= rows) continue;
        const fade = 1 - k / drop.length;
        context.globalAlpha = k ? .68 * fade * fade : 1;
        context.fillStyle = k ? color : '#eafff2';
        const glyph = RAIN[Math.floor(hash(drop.col * 977 + row * 131 + (k ? 0 : step)) * RAIN.length)];
        context.fillText(glyph, x, (row + .5) * CELL_HEIGHT);
      }
    }
    context.globalAlpha = 1;
  }

  /** Barrido de escáner: al montar (revela el cifrado de arriba abajo) y cada pocos segundos. */
  function drawScan(y, strength) {
    const band = context.createLinearGradient(0, y - 46, 0, y + 2);
    band.addColorStop(0, 'transparent');
    band.addColorStop(1, cursorGlow);
    context.globalAlpha = .16 * strength;
    context.fillStyle = band;
    context.fillRect(0, y - 46, scene.width, 48);
    context.globalAlpha = .75 * strength;
    context.fillRect(0, y, scene.width, 1.2);
    context.globalAlpha = 1;
  }

  /** Mira del cursor: anillos que giran, marcas y lectura de "acceso". */
  function drawHud(now) {
    const { x, y, amount } = pointer;
    const radius = Math.min(188, scene.width * .59) * amount * .97;
    if (radius < 8) return;
    const spin = now / 900;
    context.save();
    context.strokeStyle = cursorGlow;
    context.fillStyle = cursorGlow;
    context.shadowColor = cursorGlow;
    context.shadowBlur = 8;
    context.globalAlpha = .75 * amount;
    context.lineWidth = 1.3;
    for (let i = 0; i < 4; i++) {
      const start = spin + i * Math.PI / 2;
      context.beginPath();
      context.arc(x, y, radius, start, start + Math.PI / 5);
      context.stroke();
    }
    context.globalAlpha = .45 * amount;
    context.setLineDash([2, 7]);
    context.beginPath();
    context.arc(x, y, radius * .64, -spin * 1.4, -spin * 1.4 + Math.PI * 2);
    context.stroke();
    context.setLineDash([]);
    context.globalAlpha = .8 * amount;
    for (let i = 0; i < 4; i++) {
      const angle = i * Math.PI / 2;
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      context.beginPath();
      context.moveTo(x + cos * (radius + 4), y + sin * (radius + 4));
      context.lineTo(x + cos * (radius + 13), y + sin * (radius + 13));
      context.stroke();
    }
    context.shadowBlur = 0;
    context.font = `600 10px ${MONO}`;
    context.textBaseline = 'middle';
    const right = x + radius * .74 + 86 < scene.width;
    context.textAlign = right ? 'left' : 'right';
    const labelX = x + (right ? 1 : -1) * radius * .74;
    const labelY = Math.max(16, y - radius * .74);
    const granted = amount > .97;
    context.globalAlpha = amount;
    context.fillText(granted ? '> ACCESS GRANTED' : `> DECRYPT ${Math.round(amount * 100)}%`, labelX, labelY);
    context.globalAlpha = .6 * amount;
    context.fillText(`0x${hexOf(hash(Math.floor(x) * 7919 + Math.floor(y) * 104729))}`, labelX, labelY + 13);
    context.restore();
  }

  /** Línea de comandos al pie, con el comando que se "teclea" y cursor parpadeante. */
  function drawPrompt(now, animate) {
    const command = `root@kinora:~# ./decrypt --target ${handle || 'profile'} --cipher aes-256`;
    const typed = animate ? Math.max(0, Math.floor((now - bootAt - 350) / 32)) : command.length;
    const text = command.slice(0, typed);
    const y = scene.height - 16;
    context.save();
    context.font = `600 11px ${MONO}`;
    context.textAlign = 'left';
    context.textBaseline = 'middle';
    const width = Math.min(scene.width - 60, context.measureText(command).width + 34);
    context.globalAlpha = .82;
    context.fillStyle = '#010805';
    context.fillRect(10, y - 11, width, 22);
    context.globalAlpha = .55;
    context.strokeStyle = cursorGlow;
    context.lineWidth = 1;
    context.strokeRect(10.5, y - 10.5, width - 1, 21);
    context.globalAlpha = 1;
    context.fillStyle = color;
    context.shadowColor = color;
    context.shadowBlur = 6;
    context.fillText(text, 18, y, width - 30);
    if (!animate || Math.floor(now / 530) % 2 === 0) {
      const caret = Math.min(18 + context.measureText(text).width + 2, 10 + width - 14);
      context.fillRect(caret, y - 6, 7, 12);
    }
    context.restore();
  }

  /** Cortes de glitch: bandas horizontales desplazadas con separación de color. */
  function drawGlitch(now) {
    if (!glitch && now >= nextGlitch) {
      const bands = Math.round(random(2, 5));
      glitch = {
        until: now + random(110, 260),
        bands: Array.from({ length: bands }, () => ({
          y: random(0, scene.height - 30),
          height: random(4, 26),
          shift: random(-24, 24),
        })),
      };
    }
    if (!glitch) return;
    if (now > glitch.until) {
      glitch = null;
      nextGlitch = now + random(2600, 6800);
      return;
    }
    context.save();
    context.setTransform(1, 0, 0, 1, 0, 0);
    for (const band of glitch.bands) {
      const y = Math.round(band.y * density);
      const height = Math.max(1, Math.round(band.height * density));
      const shift = Math.round(band.shift * density);
      context.drawImage(canvas, 0, y, canvas.width, height, shift, y, canvas.width, height);
      context.globalCompositeOperation = 'lighter';
      context.globalAlpha = .28;
      context.drawImage(canvas, 0, y, canvas.width, height, shift + 4 * density, y, canvas.width, height);
      context.globalCompositeOperation = 'source-over';
      context.globalAlpha = .35;
      context.fillStyle = cursorGlow;
      context.fillRect(0, y, canvas.width, Math.max(1, density));
      context.globalAlpha = 1;
    }
    context.restore();
  }

  function paint(now) {
    frame = 0;
    const elapsed = now - last;
    if (last && elapsed < FRAME_INTERVAL - .25) {
      wake();
      return;
    }
    if (needsRefresh) refresh();
    if (!scene) return;
    const animate = !motion.matches;
    const dt = last ? Math.min(elapsed, 50) : 24;
    last = now;
    if (!bootAt) {
      bootAt = now;
      nextGlitch = now + BOOT_MS + random(900, 2400);
    }
    const mix = animate ? 1 - Math.exp(-dt / 41) : 1;
    pointer.amount += (target - pointer.amount) * mix;
    if (Math.abs(target - pointer.amount) < .012) pointer.amount = target;
    const glyphTick = animate ? Math.floor(now / GLYPH_INTERVAL) : 0;
    if (dirty) {
      paintCipherLayer(layer, glyphs, scene, color, density);
      paintedTick = -1;
      dirty = false;
    }
    if (paintedTick !== glyphTick) {
      paintChangingGlyphs(glyphContext, scene, color, glyphTick);
      paintedTick = glyphTick;
    }

    context.setTransform(density, 0, 0, density, 0, 0);
    context.clearRect(0, 0, scene.width, scene.height);
    const booting = animate && now - bootAt < BOOT_MS;
    const sweep = booting ? scene.height * ((now - bootAt) / BOOT_MS) ** .8 : scene.height;
    context.save();
    if (booting) {
      context.beginPath();
      context.rect(0, 0, scene.width, sweep);
      context.clip();
    }
    context.drawImage(layer, 0, 0, scene.width, scene.height);
    context.drawImage(glyphs, 0, 0, scene.width, scene.height);
    if (animate) drawRain(dt, now);
    context.restore();
    if (booting) {
      // Lo que el escáner aún no alcanzó queda casi negro.
      context.globalAlpha = .94;
      context.fillStyle = '#010805';
      context.fillRect(0, sweep, scene.width, scene.height - sweep);
      context.globalAlpha = 1;
      drawScan(sweep, 1);
    } else if (animate) {
      const phase = (now - bootAt - BOOT_MS) % SCAN_EVERY_MS;
      if (phase < SCAN_MS) drawScan(scene.height * (phase / SCAN_MS), .55);
    }

    if (pointer.amount > .01 && wavefront) {
      wavefront.update(scene.pixels, pointer, animate, cursorGlow);
      wavefront.draw(context);
      if (animate) drawHud(now);
    }
    drawPrompt(now, animate);
    if (animate && !booting) drawGlitch(now);

    if (animate || pointer.amount !== target) wake();
    else last = 0;
  }

  function refresh() {
    needsRefresh = false;
    const previous = scene;
    scene = samplePanel(panel, canvas, buffer, sample);
    if (!scene) return;
    const scale = bufferScale(scene.width, scene.height, MAX_CANVAS_PIXELS, 2);
    if (scene.width !== previous?.width || scene.height !== previous?.height || density !== scale) {
      density = scale;
      canvas.width = Math.max(1, Math.round(scene.width * density));
      canvas.height = Math.max(1, Math.round(scene.height * density));
      wavefront = createWavefront(scene.width, scene.height);
      seedRain();
    }
    rect = canvas.getBoundingClientRect();
    dirty = true;
  }

  function invalidate() {
    needsRefresh = true;
    wake();
  }

  function aim(event) {
    if (event.pointerType === 'touch') return;
    if (!target || !rect) rect = canvas.getBoundingClientRect();
    pointer.x = event.clientX - rect.left;
    pointer.y = event.clientY - rect.top;
    target = 1;
    wake();
  }

  function leave() {
    target = 0;
    wake();
  }

  function syncMode() {
    const hidden = revealed || keyboard;
    canvas.style.visibility = hidden ? 'hidden' : '';
    panel.classList.toggle('is-decrypt-live', !hidden);
    stop();
    wake();
  }

  const on = { signal: events.signal };
  panel.addEventListener('pointerenter', aim, on);
  panel.addEventListener('pointermove', aim, on);
  panel.addEventListener('pointerleave', leave, on);
  panel.addEventListener('pointercancel', leave, on);
  panel.addEventListener('focusin', event => {
    keyboard = event.target.matches(':focus-visible:not(.profile__decrypt-toggle)');
    syncMode();
  }, on);
  panel.addEventListener('focusout', event => {
    if (panel.contains(event.relatedTarget)) return;
    keyboard = false;
    syncMode();
  }, on);
  // Las páginas del perfil tienen scroll propio: al moverlas hay que volver a leer el texto.
  window.addEventListener('scroll', event => {
    if (event.target instanceof Node && panel.contains(event.target)) invalidate();
    else rect = canvas.getBoundingClientRect();
  }, { ...on, capture: true, passive: true });
  motion.addEventListener?.('change', () => {
    stop();
    wake();
  }, on);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop();
    else wake();
  }, on);

  const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(invalidate) : null;
  const intersection = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        if (visible) wake();
        else stop();
      })
    : null;
  const content = new MutationObserver(changes => {
    if (changes.some(change => change.target !== canvas && change.target !== panel)) invalidate();
  });
  sizes?.observe(panel);
  intersection?.observe(panel);
  content.observe(panel, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'style'] });
  window.addEventListener('resize', invalidate, on);
  document.fonts?.addEventListener('loadingdone', invalidate, on);
  syncMode();

  return {
    setOptions(next) {
      if (color !== next.color && HEX_COLOR.test(next.color)) {
        color = next.color;
        dirty = true;
      }
      if (HEX_COLOR.test(next.cursorGlow)) cursorGlow = next.cursorGlow;
      if (typeof next.handle === 'string') handle = next.handle;
      if (revealed !== next.revealed) {
        revealed = next.revealed;
        syncMode();
      } else {
        wake();
      }
    },
    destroy() {
      stop();
      events.abort();
      sizes?.disconnect();
      intersection?.disconnect();
      content.disconnect();
      panel.classList.remove('is-decrypt-live');
    },
  };
}
