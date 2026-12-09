const SAMPLE_SCALE = .58;
const clamp = (value, min = 0, max = 1) => Math.max(min, Math.min(max, value));
const smooth = value => {
  const t = clamp(value);
  return t * t * (3 - 2 * t);
};

export function createWavefront(width, height) {
  const mask = document.createElement('canvas');
  const fringe = document.createElement('canvas');
  const columns = Math.max(1, Math.ceil(width * SAMPLE_SCALE));
  const rows = Math.max(1, Math.ceil(height * SAMPLE_SCALE));
  mask.width = fringe.width = columns;
  mask.height = fringe.height = rows;
  const maskContext = mask.getContext('2d');
  const fringeContext = fringe.getContext('2d');
  if (!maskContext || !fringeContext) return null;
  const erase = maskContext.createImageData(columns, rows);
  const spectrum = fringeContext.createImageData(columns, rows);
  const squaredX = new Float32Array(columns);
  const squaredY = new Float32Array(rows);
  const rippleX = new Float32Array(columns);
  const rippleY = new Float32Array(rows);
  const shearX = new Float32Array(rows);
  const shearY = new Float32Array(columns);
  let previous;

  return {
    update(source, { x: cursorX, y: cursorY, amount }, animate, glowColor) {
      if (previous?.source === source && previous.x === cursorX && previous.y === cursorY
        && previous.amount === amount && previous.animate === animate && previous.glowColor === glowColor) return;
      previous = { source, x: cursorX, y: cursorY, amount, animate, glowColor };
      const rgb = parseInt(glowColor.slice(1), 16);
      const glowRed = rgb >>> 16;
      const glowGreen = (rgb >>> 8) & 255;
      const glowBlue = rgb & 255;
      const phase = animate ? cursorX * .016 - cursorY * .011 : 0;
      const outer = Math.min(188, width * .59) * amount;
      const inner = outer * .55;
      const feather = outer - inner;
      const wobble = animate ? amount : 0;
      const stepX = width / columns;
      const stepY = height / rows;
      for (let x = 0; x < columns; x++) {
        const position = (x + .5) * stepX;
        const relative = position - cursorX;
        squaredX[x] = (relative / 1.10) ** 2;
        rippleX[x] = wobble * (5.3 * Math.sin(relative * .044 + phase) + 1.8 * Math.sin(relative * .097));
        shearY[x] = wobble * 1.3 * Math.sin(position * .087 - phase);
      }
      for (let y = 0; y < rows; y++) {
        const position = (y + .5) * stepY;
        const relative = position - cursorY;
        squaredY[y] = (relative / .96) ** 2;
        rippleY[y] = wobble * (6.4 * Math.sin(relative * .046 - phase * .8) + 1.7 * Math.sin(relative * .090));
        shearX[y] = wobble * (2.8 * Math.sin(position * .090 + phase) + 1.1 * Math.sin(position * .045));
      }

      const erased = erase.data;
      const split = spectrum.data;
      for (let y = 0, index = 0; y < rows; y++) {
        for (let x = 0; x < columns; x++, index += 4) {
          const distance = Math.sqrt(squaredX[x] + squaredY[y]) + rippleX[x] + rippleY[y];
          const transition = (distance - inner) / feather;
          erased[index + 3] = (1 - smooth(transition)) * 255;
          split[index + 3] = 0;
          const falloff = (transition - .5) / .86;
          if (Math.abs(falloff) >= 1) continue;

          const lens = smooth((transition + .06) / .29) * (1 - smooth((transition - .45) / .48)) * wobble;
          const bloom = (1 - falloff * falloff) ** 3 * .15 * amount;
          if (!lens) {
            split[index] = glowRed;
            split[index + 1] = glowGreen;
            split[index + 2] = glowBlue;
            split[index + 3] = bloom * 255;
            continue;
          }
          const row = clamp(Math.floor((y + .5) * stepY + shearY[x] * lens), 0, height - 1) * width;
          const center = (x + .5) * stepX + shearX[y] * lens;
          const spread = 3.8 * lens;
          const red = source[(row + clamp(Math.floor(center - spread), 0, width - 1)) * 4];
          const green = source[(row + clamp(Math.floor(center), 0, width - 1)) * 4 + 1];
          const blue = source[(row + clamp(Math.floor(center + spread), 0, width - 1)) * 4 + 2];
          const aberration = lens * (.12 + .72 * clamp((Math.max(red, green, blue) - 32) / 143));
          const glow = bloom * (1 - aberration);
          const alpha = aberration + glow;
          if (alpha < 1 / 255) continue;
          split[index] = (red * aberration + glowRed * glow) / alpha;
          split[index + 1] = (green * aberration + glowGreen * glow) / alpha;
          split[index + 2] = (blue * aberration + glowBlue * glow) / alpha;
          split[index + 3] = alpha * 255;
        }
      }
      maskContext.putImageData(erase, 0, 0);
      fringeContext.putImageData(spectrum, 0, 0);
    },
    draw(context) {
      context.globalCompositeOperation = 'destination-out';
      context.drawImage(mask, 0, 0, width, height);
      context.globalCompositeOperation = 'source-over';
      context.drawImage(fringe, 0, 0, width, height);
    },
  };
}
