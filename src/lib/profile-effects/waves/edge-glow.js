const clamp = value => Math.max(0, Math.min(1, value));

function falloff(distance) {
  const power = 1 + distance * distance;
  return 1 / (power * power);
}

export function createEdgeGlow(canvas, card) {
  const context = canvas.getContext('2d');
  if (!context) return null;
  let surface;
  let restingPalette;

  return {
    resize(scale) {
      const cardWidth = card.clientWidth;
      const cardHeight = card.clientHeight;
      const halfWidth = cardWidth / 2;
      const halfHeight = cardHeight / 2;
      const radius = Math.min(halfWidth, halfHeight, parseFloat(getComputedStyle(card).borderTopLeftRadius) || 0);
      const cssWidth = canvas.clientWidth;
      const cssHeight = canvas.clientHeight;
      const left = -canvas.offsetLeft;
      const top = -canvas.offsetTop;
      const width = Math.max(1, Math.round(cssWidth * scale));
      const height = Math.max(1, Math.round(cssHeight * scale));
      canvas.width = width;
      canvas.height = height;

      const columns = Float32Array.from({ length: width }, (_, x) => ((x + .5) * cssWidth / width - left) / cardWidth);
      const rows = Float32Array.from({ length: height }, (_, y) => ((y + .5) * cssHeight / height - top) / cardHeight);
      const spread = new Float32Array(width * height);
      const core = new Float32Array(width * height);
      const indices = [];

      for (let row = 0; row < height; row++) {
        const dy = Math.abs(rows[row] * cardHeight - halfHeight) - halfHeight + radius;
        for (let col = 0; col < width; col++) {
          const dx = Math.abs(columns[col] * cardWidth - halfWidth) - halfWidth + radius;
          const distance = Math.hypot(Math.max(dx, 0), Math.max(dy, 0)) + Math.min(Math.max(dx, dy), 0) - radius;
          if (distance < -44) continue;
          const index = row * width + col;
          indices.push(index);
          core[index] = falloff((distance + 1.15) / 1.95);
          const bound = Math.min((col + .5) * cssWidth / width, (width - col - .5) * cssWidth / width,
            (row + .5) * cssHeight / height, (height - row - .5) * cssHeight / height);
          const fade = clamp(Math.min(distance + 44, bound) / 10);
          spread[index] = (.69 * falloff(distance / 8) + .48 * falloff(distance / 22)
            + .25 * falloff(distance / 37)) * fade * fade;
        }
      }

      surface = {
        width, height, columns, rows, spread, core, indices,
        front: new Float32Array(width),
        image: context.createImageData(width, height),
      };
      restingPalette = undefined;
    },
    draw({ frontAt, origin, strength, charge }, palette) {
      const resting = strength + charge < .007;
      if (resting && restingPalette === palette) return;

      const { width, columns, rows, spread, core, indices, front, image } = surface;
      const pixels = image.data;
      if (!resting) {
        for (let col = 0; col < width; col++) front[col] = frontAt(columns[col]);
      }
      const chargeWidth = 6.5 - 3.7 * charge;
      const chargeHeight = 11 - 5 * charge;

      for (const index of indices) {
        const col = index % width;
        const y = rows[Math.floor(index / width)];
        const x = columns[col];
        let energy = 0;
        if (!resting) {
          const distance = y - front[col];
          const crest = strength * (.93 * falloff(distance * 10) + .37 * falloff((distance - .062) * 6.4));
          const source = charge * 1.58 * falloff((x - origin) * chargeWidth) * falloff((y - .995) * chargeHeight);
          energy = crest + source;
        }
        const offset = index * 4;
        const side = 1 - clamp(Math.min(x, 1 - x) * 12);
        const alpha = Math.round(clamp(spread[index] * (.16 + .13 * side + .86 * energy)
          + core[index] * (.54 + .16 * side + .86 * energy)) * 255);
        pixels[offset + 3] = alpha;
        if (!alpha) continue;
        const tint = clamp(x * .62 + (1 - y) * .38);
        const white = (.36 + .08 * side + .48 * clamp(energy)) * core[index];
        for (let channel = 0; channel < 3; channel++) {
          const color = palette.cool[channel] * (1 - tint) + palette.warm[channel] * tint;
          pixels[offset + channel] = color + (250 - color) * white;
        }
      }
      context.putImageData(image, 0, 0);
      restingPalette = resting ? palette : undefined;
    },
  };
}
