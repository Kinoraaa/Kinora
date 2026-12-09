const FRAME_INTERVAL = 1000 / 30;
// Tope alto: quien manda es el ajuste por coste de fotograma de `draw`.
const MAX_FIELD_PIXELS = 700_000;
const TAU = Math.PI * 2;
const NOISE_SIZE = 128;
const NOISE_MASK = NOISE_SIZE - 1;

function randomStream(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}

const randomNoise = randomStream(8137);
const noiseTable = Float32Array.from({ length: NOISE_SIZE ** 2 }, randomNoise);
const mix = (a, b, t) => a + (b - a) * t;
const ease = t => t * t * (3 - 2 * t);
const smooth = (a, b, v) => ease(Math.max(0, Math.min(1, (v - a) / (b - a))));

function makePalette(hex) {
  const color = [1, 3, 5].map(index => Number.parseInt(hex.slice(index, index + 2), 16));
  const tint = (gain, white) => color.map(channel => mix(channel * gain, 255, white));
  const [rimR, rimG, rimB] = tint(1, .30);
  const [haloR, haloG, haloB] = tint(.89, 0);
  const [flameR, flameG, flameB] = tint(.88, .015);
  const [hotR, hotG, hotB] = tint(1, .72);
  // Puntas: más oscuras y corridas al rojo (en un color frío, solo más oscuras).
  const [emberR, emberG, emberB] = color.map((channel, i) => channel * (i === 0 ? .92 : .52) + (i === 0 ? 30 : 0));
  const [smokeR, smokeG, smokeB] = color.map(channel => 25 + channel * .36);
  const css = channels => `rgb(${channels.map(Math.round).join(' ')})`;
  return {
    rimR, rimG, rimB, haloR, haloG, haloB, flameR, flameG, flameB, emberR, emberG, emberB,
    hotR, hotG, hotB, smokeR, smokeG, smokeB,
    sparkHalo: css(tint(1, .08)),
    sparkCore: css(tint(1, .76)),
  };
}

function noise(x, y) {
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  const left = ix & NOISE_MASK;
  const right = (ix + 1) & NOISE_MASK;
  const top = (iy & NOISE_MASK) * NOISE_SIZE;
  const bottom = ((iy + 1) & NOISE_MASK) * NOISE_SIZE;
  const tx = ease(x - ix);
  const ty = ease(y - iy);
  return mix(
    mix(noiseTable[top + left], noiseTable[top + right], tx),
    mix(noiseTable[bottom + left], noiseTable[bottom + right], tx),
    ty,
  );
}

function glow(distance, radius) {
  const ratio = distance / radius;
  const falloff = 1 + ratio * ratio;
  return 1 / (falloff * falloff);
}

// Brasas: la mayoría salen del borde superior y algunas trepan por los laterales.
const EMBERS = 40;

function makeSparks() {
  const random = randomStream(271);
  return Array.from({ length: EMBERS }, (_, index) => {
    const side = index % 4 === 3 ? (index % 8 === 3 ? -1 : 1) : 0;
    return {
      side,
      x: .06 + random() * .88,
      y: .15 + random() * .7,
      phase: random(),
      life: 1.6 + random() * 2.6,
      rise: 70 + random() * 90,
      drift: (random() - .5) * 38,
      sway: 4 + random() * 10,
      swayRate: 3 + random() * 5,
      size: .55 + random() * .85,
      flicker: 7 + random() * 15,
    };
  });
}

/** Lenguas de fuego repartidas por el ancho real: así una tarjeta ancha no aplana el fuego. */
function makeTongues(cardWidth) {
  const random = randomStream(Math.round(cardWidth) * 7 + 3);
  const count = Math.max(4, Math.round(cardWidth / 58));
  return Array.from({ length: count }, (_, index) => ({
    center: ((index + .5 + (random() - .5) * .7) / count) * cardWidth,
    width: 17 + random() * 17,
    height: .62 + random() * .5,
    speed: 1.3 + random() * 1.6,
    phase: random() * TAU,
  }));
}

function buildField(context, canvas, geometry, scale) {
  const { cssWidth, cssHeight, cardWidth, cardHeight, sidePadding, topPadding } = geometry;
  const radius = Math.min(geometry.radius, cardWidth / 2, cardHeight / 2);
  canvas.width = Math.max(1, Math.round(cssWidth * scale));
  canvas.height = Math.max(1, Math.round(cssHeight * scale));
  const width = canvas.width;
  const height = canvas.height;
  const scaleX = width / cssWidth;
  const scaleY = height / cssHeight;
  const halfWidth = cardWidth / 2;
  const halfHeight = cardHeight / 2;
  const insideGlow = 24;
  const outsideGlow = Math.min(26, sidePadding + 10);
  // Altura del fuego según el tamaño de la tarjeta, sin salirse del espacio de arriba.
  const flameReach = Math.max(54, Math.min(topPadding - 12, 64 + cardWidth * .07));
  const count = width * height;
  const columns = Array.from({ length: width }, (_, index) => {
    const x = (index + .5) / scaleX - sidePadding;
    const fromCenter = Math.abs(x - halfWidth);
    const cornerX = Math.max(0, fromCenter - (halfWidth - radius));
    const top = radius - Math.sqrt(Math.max(0, radius * radius - cornerX * cornerX));
    return {
      x, cornerX, top,
      sideFade: smooth(0, 8, Math.min(x + sidePadding, cssWidth - sidePadding - x)),
      reach: 1 - smooth(halfWidth - radius * .55, halfWidth + 4, fromCenter),
      flameHeight: 0,
      hotspot: 0,
    };
  });
  const field = {
    width, scaleX, scaleY, cardWidth, cardHeight, sidePadding, topPadding, columns, insideGlow, outsideGlow,
    flameReach, halfWidth, halfHeight, radius,
    tongues: makeTongues(cardWidth),
    image: context.createImageData(width, height),
    active: new Uint32Array(count),
    edge: new Float32Array(count),
    side: new Float32Array(count),
    activeCount: 0,
  };

  for (let row = 0; row < height; row++) {
    const y = (row + .5) / scaleY - topPadding;
    const edgeY = Math.abs(y - halfHeight) - (halfHeight - radius);
    for (let col = 0; col < width; col++) {
      const { x, cornerX, top, reach } = columns[col];
      const edgeX = Math.abs(x - halfWidth) - (halfWidth - radius);
      const distance = Math.hypot(cornerX, Math.max(0, edgeY))
        + Math.min(0, Math.max(edgeX, edgeY)) - radius;
      const insidePlume = reach > .005 && y <= top + 9 && y >= top - flameReach * 1.9;
      if (!insidePlume && (distance < -insideGlow || distance > outsideGlow)) continue;
      const index = row * width + col;
      field.active[field.activeCount++] = index;
      field.edge[index] = distance;
      // 1 en los laterales, 0 arriba y abajo (las esquinas mezclan).
      field.side[index] = smooth(-6, 6, edgeX - edgeY);
    }
  }

  return field;
}

function drawFire(context, field, time, sparks, palette) {
  const {
    width, scaleX, scaleY, cardWidth, cardHeight, sidePadding, topPadding, columns, insideGlow, outsideGlow,
    flameReach, tongues, image, active, activeCount, edge, side,
  } = field;
  const {
    rimR, rimG, rimB, haloR, haloG, haloB, flameR, flameG, flameB, emberR, emberG, emberB,
    hotR, hotG, hotB, smokeR, smokeG, smokeB, sparkHalo, sparkCore,
  } = palette;
  const pixels = image.data;
  const fireTime = time * 1.15;

  // Altura de cada columna: lenguas que «lamen» (suben y bajan a su ritmo) + ruido.
  for (const column of columns) {
    const x = column.x;
    let tongue = 0;
    for (const t of tongues) {
      const dx = (x - t.center) / t.width;
      if (dx > 3 || dx < -3) continue;
      const lick = .72 + .2 * Math.sin(fireTime * t.speed + t.phase) + .16 * noise(t.phase * 9 + fireTime * 1.7, 3.1);
      tongue = Math.max(tongue, Math.exp(-dx * dx) * t.height * lick);
    }
    const broad = noise(x * .02 + 14.8, fireTime * .6);
    column.hotspot = tongue;
    column.flameHeight = flameReach * (.22 + .78 * tongue) * (.82 + broad * .36);
  }

  for (let pixel = 0; pixel < activeCount; pixel++) {
    const index = active[pixel];
    const row = Math.floor(index / width);
    const { x, top, reach, flameHeight, hotspot, sideFade } = columns[index % width];
    const y = (row + .5) / scaleY - topPadding;
    const rise = top - y;
    const distance = edge[index];
    const sideness = side[index];
    const nearEdge = distance > -insideGlow && distance < outsideGlow;
    let rim = 0;
    let halo = 0;
    let flame = 0;
    let smoke = 0;
    let heat = 0;

    if (nearEdge) {
      // Y crece hacia abajo: sumar tiempo a la coordenada hace que el ruido suba.
      const flicker = noise(x * .061 + time * .52, y * .061 + time * 1.4);
      const melt = noise(x * .026 + 31, y * .035 + time * .7);
      const edgeShift = distance + (melt - .51) * 5 + (flicker - .45) * 2.8;
      const variation = .3 + .7 * smooth(.12, .83, flicker * .7 + melt * .3);
      const edgeFade = smooth(-insideGlow, -3, distance) * (1 - smooth(12, outsideGlow, distance));
      rim = glow(edgeShift, 1.35 + flicker * 1.85) * variation * edgeFade * .72;
      halo = glow(edgeShift, 8 + melt * 4) * variation * edgeFade * .49;

      // Laterales: fuego líquido que trepa por el borde y se despega en lenguas.
      if (sideness > .02 && distance > -3) {
        const along = y / cardHeight;
        const climb = time * 2.3;
        const flow = noise(x * .11 + 7, y * .05 + climb) * .62 + noise(x * .23 - 4, y * .12 + climb * 1.7) * .38;
        const tall = .55 + .45 * (1 - Math.max(0, Math.min(1, along)));
        const lick = Math.min(sidePadding - 1, 3 + 12 * smooth(.3, .9, flow)) * tall;
        const reachOut = 1 - smooth(lick * .25, lick, Math.max(0, distance));
        const body = reachOut * smooth(.32, .62, flow) * smooth(-3, 1, distance) * sideness;
        flame = Math.max(flame, body * .95);
        heat = Math.max(heat, body * smooth(.55, 1, 1 - distance / Math.max(1, lick)) * .7);
      }
    }

    if (reach > .005 && rise >= -9) {
      const lift = Math.max(0, rise);
      const height = Math.max(6, flameHeight * (.25 + .75 * reach));
      const t = lift / height;
      // Turbulencia que sube: el dominio se deforma con la altura (puntas que se curvan).
      const warp = (noise(x * .028 + 42, lift * .03 - fireTime * 1.5) - .5) * lift * .7;
      const u = (x + warp) * .05;
      const v = lift * .052 - fireTime * 2.9;
      const flow = noise(u, v) * .55 + noise(u * 2.1 + 7, v * 2.1 - 3) * .3 + noise(u * 4.3 - 11, v * 4.4 + 5) * .15;
      if (t < 1.6) {
        const fuel = 1 - t + (flow - .5) * (.55 + t * .95);
        const root = smooth(-9, 2, rise);
        const density = smooth(.02, .34, fuel);
        const tongue = Math.min(1, density * root * reach * (1 + hotspot * .25));
        if (tongue > flame) flame = tongue;
        heat = Math.max(heat, smooth(.3, .95, fuel) * (.55 + hotspot * .45));
      }
      const veil = smooth(.42, .86, noise(u * .6 + 51, v * .5 + 17));
      smoke = veil * smooth(height * .7, height * 1.2, lift) * (1 - smooth(height * 1.3, height * 1.9, lift))
        * (.08 + .12 * smooth(.16, .72, flow)) * reach * (1 - flame);
    }

    const total = rim + halo + flame + smoke;
    const offset = index * 4;
    pixels[offset + 3] = Math.min(1, total) * sideFade * 255;
    if (total < .002) continue;
    // Temperatura: punta rojiza → color de la llama → núcleo casi blanco.
    const warm = smooth(0, .45, heat);
    const white = smooth(.5, 1, heat);
    const fR = mix(mix(emberR, flameR, warm), hotR, white);
    const fG = mix(mix(emberG, flameG, warm), hotG, white);
    const fB = mix(mix(emberB, flameB, warm), hotB, white);
    pixels[offset] = (rim * rimR + halo * haloR + flame * fR + smoke * smokeR) / total;
    pixels[offset + 1] = (rim * rimG + halo * haloG + flame * fG + smoke * smokeG) / total;
    pixels[offset + 2] = (rim * rimB + halo * haloB + flame * fB + smoke * smokeB) / total;
  }

  context.putImageData(image, 0, 0);
  context.setTransform(scaleX, 0, 0, scaleY, 0, 0);
  context.globalCompositeOperation = 'lighter';
  context.lineCap = 'round';

  for (const spark of sparks) {
    const age = time / spark.life + spark.phase;
    const cycle = Math.floor(age);
    const life = age - cycle;
    const seed = noise(cycle * 3.17 + spark.phase * 93.1, spark.x * 87);
    const along = (spark.x + (seed - .5) * .12) * cardWidth;
    let x0;
    let y0;
    let dirX = 0;
    if (spark.side) {
      x0 = sidePadding + (spark.side > 0 ? cardWidth + 2 : -2);
      y0 = topPadding + spark.y * cardHeight;
      dirX = spark.side * 10;
    } else {
      x0 = sidePadding + along;
      y0 = topPadding - 4;
    }
    const position = at => {
      const lift = spark.rise * at + 14 * at * at;
      return [
        x0 + (spark.drift + dirX) * at + Math.sin(at * spark.swayRate + spark.phase * TAU) * spark.sway * at,
        y0 - lift,
      ];
    };
    const [x, y] = position(life);
    const [px, py] = position(Math.max(0, life - .045));
    const flicker = .7 + Math.sin(spark.flicker * time + spark.phase * TAU) * .3;
    const fade = smooth(.02, .12, life) * (1 - smooth(.45, 1, life));
    const cool = smooth(.15, .8, life);
    const size = spark.size * (1.1 - cool * .45);
    const alpha = Math.min(1, fade * flicker);
    if (alpha < .02) continue;
    context.globalAlpha = alpha * .55;
    context.fillStyle = sparkHalo;
    context.beginPath();
    context.arc(x, y, size * 2.6, 0, TAU);
    context.fill();
    context.globalAlpha = alpha;
    context.strokeStyle = cool > .6 ? sparkHalo : sparkCore;
    context.lineWidth = size;
    context.beginPath();
    context.moveTo(px, py);
    context.lineTo(x, y);
    context.stroke();
  }
  context.globalCompositeOperation = 'source-over';
  context.globalAlpha = 1;
}

export function createFlameRenderer(canvas, onFirstFrame) {
  const context = canvas.getContext('2d', { alpha: true, desynchronized: true });
  if (!context) throw new Error('Canvas 2D no está disponible.');

  const sparks = makeSparks();
  const useAnimationFrame = typeof globalThis.requestAnimationFrame === 'function';
  const schedule = useAnimationFrame
    ? callback => globalThis.requestAnimationFrame(callback)
    : callback => setTimeout(() => callback(performance.now()), Math.ceil(FRAME_INTERVAL));
  const cancel = useAnimationFrame
    ? handle => globalThis.cancelAnimationFrame(handle)
    : clearTimeout;

  let field;
  let geometry;
  let palette;
  let previousColor;
  let frameRequest;
  let previous = 0;
  let time = 0;
  let fieldScale = .70;
  let averageCost = 0;
  let frameCount = 0;

  function draw(frameTime) {
    const pixelScale = Math.sqrt(MAX_FIELD_PIXELS / (geometry.cssWidth * geometry.cssHeight));
    field ??= buildField(context, canvas, geometry, Math.min(fieldScale, pixelScale));
    const start = performance.now();
    drawFire(context, field, frameTime, sparks, palette);
    if (onFirstFrame) {
      onFirstFrame();
      onFirstFrame = undefined;
    }
    const cost = performance.now() - start;
    averageCost = frameCount === 0 ? cost : mix(averageCost, cost, .14);
    if (++frameCount < 48) return;
    // Sube hasta la densidad de la pantalla (máx. 1.5) en pasos proporcionales.
    const nextScale = averageCost > 20 ? fieldScale * .86 : averageCost < 10 ? fieldScale * 1.15 : fieldScale;
    const ceiling = Math.min(pixelScale, Math.max(.88, Math.min(1.5, geometry.density || 1)));
    const bounded = Math.max(.48, Math.min(ceiling, nextScale));
    if (bounded !== fieldScale) {
      fieldScale = bounded;
      field = undefined;
    }
    frameCount = 0;
  }

  function tick(now) {
    frameRequest = schedule(tick);
    const frames = Math.floor((now - previous + .25) / FRAME_INTERVAL);
    if (frames < 1) return;
    previous += frames * FRAME_INTERVAL;
    time += Math.min(frames, 2) * FRAME_INTERVAL / 1000;
    draw(time);
  }

  function stop() {
    if (frameRequest !== undefined) cancel(frameRequest);
    frameRequest = undefined;
  }

  return {
    update(next) {
      if (!geometry || next.cssWidth !== geometry.cssWidth || next.cssHeight !== geometry.cssHeight
        || next.cardWidth !== geometry.cardWidth || next.cardHeight !== geometry.cardHeight || next.radius !== geometry.radius
        || next.sidePadding !== geometry.sidePadding || next.topPadding !== geometry.topPadding) {
        field = undefined;
      }
      geometry = next;
      if (next.color !== previousColor) {
        palette = makePalette(next.color);
        previousColor = next.color;
      }
      if (!next.visible || !next.cssWidth || !next.cssHeight) {
        stop();
      } else if (next.reducedMotion || next.paused) {
        stop();
        draw(next.reducedMotion ? 1.7 : time);
      } else if (frameRequest === undefined) {
        draw(time);
        previous = performance.now();
        frameRequest = schedule(tick);
      }
    },
    stop,
  };
}
