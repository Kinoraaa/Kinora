const TAU = 2 * Math.PI;
const wave = phase => .5 + .5 * Math.cos(phase * TAU);
const clamp = value => Math.max(0, Math.min(1, value));

export const finishes = {
  radiant: {
    brush: .73,
    colors: ['#8ddffc', '#ad8bff', '#ffa8df', '#ffcc9c', '#9af6dc'],
    pattern(x, y, grain, glint) {
      const a = wave((x + y) * 10.8);
      const b = wave((x - y) * 10.8);
      const facets = Math.floor(Math.min(a, b) * 8) / 8;
      const reflected = a * b * .27 + facets * .44;
      return [.47 * x + .33 * y + (a - b) * .23, .12 + reflected + glint * .33 + grain * .04];
    },
    detail(x, y, grain, glint) {
      const bars = wave((x + y) * 9.9) * wave((x - y) * 9.9);
      const brush = wave(78 * x + 71 * y);
      return [.93 * x + .64 * y, bars ** 4 * (.23 + brush * .25) + glint * .35];
    },
  },
  amazing: {
    brush: -.27,
    colors: ['#6f64f4', '#34d8ef', '#8af9ba', '#f5a970', '#d95fff', '#6595ff'],
    motif: { trace: traceStar, seed: 619, rotation: Math.PI },
    pattern(x, y, grain, glint) {
      const bands = wave(x * 2.8 - y * 1.86);
      return [.95 * x + 1.1 * y, .23 + bands ** 2 * .31 + grain * .04 + glint * .38];
    },
    detail(x, y, grain, glint) {
      const ribs = wave(21 * x + 16 * y) ** 7;
      return [1.31 * x - .95 * y, .04 + ribs * .16 + glint * .58];
    },
  },
  vmax: {
    brush: .57,
    colors: ['#dd6f85', '#7285ec', '#66d3ce', '#85cf95', '#b86bde'],
    pattern(x, y, grain, glint) {
      const bend = x + .22 * wave(1.3 * y + .35 * x);
      const etch = wave(28 * bend - 19 * y) ** 11;
      const bands = wave(1.2 * x + 1.5 * y);
      return [.52 * x + .67 * y + bands * .13, .15 + etch * .49 + bands * .11 + grain * .04 + glint * .22];
    },
    detail(x, y, grain, glint) {
      const scan = wave(15 * x - 12 * y) ** 6;
      const relief = wave(24 * y + 1.4 * wave(5 * x + y));
      return [.26 * x + 1.6 * y, scan * (.06 + relief * .40) + glint * .19];
    },
  },
  vstar: {
    brush: -.72,
    colors: ['#f35faf', '#a786f9', '#69dbf4', '#e5aaef', '#fc9f81'],
    motif: { trace: traceHeart, seed: 4277, rotation: .9 },
    pattern(x, y, grain, glint) {
      const ribbons = wave(3.4 * x + 1.3 * y + .12 * wave(3 * y));
      return [.83 * x - 1.22 * y, .24 + ribbons ** 3 * .32 + grain * .04 + glint * .31];
    },
    detail(x, y, grain, glint) {
      const hairline = wave(17 * x - 24 * y) ** 8;
      return [.46 * x + 1.33 * y, .05 + hairline * .14 + glint * .49];
    },
  },
  rainbow: {
    brush: .48,
    colors: ['#ff93bd', '#ffd884', '#f7ff9d', '#81fbc7', '#89cffd', '#ba9bff'],
    pattern(x, y, grain, glint) {
      const stripes = wave(2.1 * x - 3.9 * y + .22 * wave(3.8 * x + 2.4 * y));
      return [1.82 * x - 1.35 * y + .17 * stripes, .17 + stripes * .32 + grain ** 4 * .20 + glint * .46];
    },
    detail(x, y, grain, glint) {
      const bands = wave(1.46 * x + 3.6 * y);
      const engraved = wave(18 * x + 12 * y) * wave(11 * x - 19 * y);
      return [2.43 * x - 2.86 * y, bands ** 2 * (.18 + .19 * engraved) + .72 * glint];
    },
  },
  gold: {
    brush: -.45,
    engraving: 'concentric',
    colors: ['#aa841e', '#dab334', '#ffe77d', '#fff5b2', '#d9b64b'],
    pattern(x, y, grain, glint) {
      const angle = Math.atan2(y - .51, x - .46) / TAU;
      const sheets = wave(3 * angle + .22 * wave(2.6 * y - x));
      const grainBand = wave(13 * x - 18 * y);
      return [.12 + sheets * .59 + grain * .16, .28 + sheets * .32 + grain ** 3 * grainBand * .22 + glint * .40];
    },
    detail(x, y, grain, glint) {
      const facets = wave(11 * x - 9 * y) * wave(11 * x + 9 * y);
      return [.54 + .3 * facets, facets ** 5 * (.24 + grain * .16) + glint * .83];
    },
  },
};

function noise(index) {
  let value = Math.imul(index ^ (index >>> 16), 0x45d9f3b);
  value = Math.imul(value ^ (value >>> 16), 0x45d9f3b);
  return ((value ^ (value >>> 16)) >>> 0) / 4294967296;
}

function flake(x, y) {
  const cell = 6;
  const key = Math.floor(y / cell) * 1543 + Math.floor(x / cell) + 317;
  const random = noise(key);
  if (random < .42) return 0;
  const dx = x % cell - (.65 + noise(key + 5081) * 4.7);
  const dy = y % cell - (.65 + noise(key + 9929) * 4.7);
  const radius = .6 + (random - .42) * 2.8;
  return clamp(1 - Math.hypot(dx, dy) / radius) ** 1.35;
}

function traceStar(context) {
  context.moveTo(0, -1);
  for (let point = 1; point < 10; point++) {
    const angle = point * TAU / 10 - Math.PI / 2;
    const radius = point % 2 ? .44 : 1;
    context.lineTo(Math.cos(angle) * radius, Math.sin(angle) * radius);
  }
}

function traceHeart(context) {
  context.moveTo(0, .93);
  context.bezierCurveTo(-.18, .72, -1, .25, -1, -.31);
  context.bezierCurveTo(-1, -.92, -.33, -1.02, 0, -.5);
  context.bezierCurveTo(.33, -1.02, 1, -.92, 1, -.31);
  context.bezierCurveTo(1, .25, .18, .72, 0, .93);
}

export function createEngraving(motif, width, height) {
  const surface = document.createElement('canvas');
  surface.width = width;
  surface.height = height;
  const ctx = surface.getContext('2d', { willReadFrequently: true });
  const spacing = Math.min(width, height) / 9;
  ctx.lineJoin = 'round';

  for (let row = 0; row < 10; row++) {
    for (let col = 0; col < 9; col++) {
      const key = motif.seed + (row * 9 + col) * 23;
      const x = (col + .16 + .68 * noise(key)) * width / 9;
      const y = (row + .10 + .8 * noise(key + 1)) * height / 10;
      const radius = spacing * (.19 + .28 * noise(key + 2) ** 1.2);
      const angle = (noise(key + 3) * 2 - 1) * motif.rotation;

      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(angle);
      ctx.scale(radius, radius);
      ctx.beginPath();
      motif.trace(ctx);
      ctx.closePath();

      const grooves = ctx.createLinearGradient(-1, -.48, 1, .55);
      grooves.addColorStop(0, '#fff1');
      grooves.addColorStop(.34, '#fff5');
      grooves.addColorStop(.47, '#fffa');
      grooves.addColorStop(.53, '#fff2');
      grooves.addColorStop(.67, '#fff8');
      grooves.addColorStop(1, '#fff1');
      ctx.fillStyle = grooves;
      ctx.fill();
      ctx.strokeStyle = '#fffb';
      ctx.lineWidth = .9 / radius;
      ctx.stroke();
      ctx.restore();
    }
  }

  return ctx.getImageData(0, 0, width, height).data;
}

function saturateColor([red, green, blue]) {
  const luma = .2126 * red + .7152 * green + .0722 * blue;
  return [red, green, blue].map(channel => 255 * clamp((luma + (channel - luma) * 1.33) / 255));
}

export function createFoilTexture({ colors, pattern }, detail = false) {
  const size = 448;
  const surface = document.createElement('canvas');
  surface.width = surface.height = size;
  const ctx = surface.getContext('2d');
  const image = ctx.createImageData(size, size);
  const palette = colors.map(color => {
    const rgb = parseInt(color.slice(1), 16);
    return saturateColor([rgb >>> 16, (rgb >>> 8) & 255, rgb & 255]);
  });

  for (let y = 0, index = 0; y < size; y++) {
    for (let x = 0; x < size; x++, index++) {
      const grain = noise(index + 715);
      const glint = detail ? flake(x, y) : Math.max(0, (grain - .966) / .034);
      const [tone, intensity] = pattern(x / size, y / size, grain, glint);
      const sample = (tone - Math.floor(tone)) * palette.length;
      const colorIndex = Math.floor(sample);
      const a = palette[colorIndex % palette.length];
      const b = palette[(colorIndex + 1) % palette.length];
      const mix = sample - colorIndex;
      const px = index * 4;
      const white = detail ? glint * .72 : 0;
      const baseWeight = (1 - mix) * (1 - white);
      const nextWeight = mix * (1 - white);
      const highlight = 255 * white;
      image.data[px] = a[0] * baseWeight + b[0] * nextWeight + highlight;
      image.data[px + 1] = a[1] * baseWeight + b[1] * nextWeight + highlight;
      image.data[px + 2] = a[2] * baseWeight + b[2] * nextWeight + highlight;
      image.data[px + 3] = 255 * clamp(intensity * 1.08);
    }
  }
  ctx.putImageData(image, 0, 0);
  return surface;
}
