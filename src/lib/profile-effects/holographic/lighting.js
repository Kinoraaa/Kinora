import { createEngraving } from './foil.js';

const clamp = value => Math.max(0, Math.min(1, value));
const CAMERA = [0, 0, 2.8];
const KEY_LIGHT = [-.9, -.65, 2.15];
const FILL_LIGHT = [.96, .62, 2.2];
const SPECTRUM = Array.from({ length: 96 }, (_, index) => {
  const phase = index * Math.PI / 48;
  return [0, -2.0944, 2.0944].map(offset => 144 + 111 * Math.cos(phase + offset));
});

function cardSpace([x, y, z], cosX, sinX, cosY, sinY) {
  const depth = z * cosX - y * sinX;
  return [x * cosY - depth * sinY, y * cosX + z * sinX, x * sinY + depth * cosY];
}

function createMap(width, height) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext('2d');
  return { canvas, context, image: context.createImageData(width, height) };
}

function createConcentricRelief(width, height, columns, rows) {
  const relief = new Float32Array(columns * rows * 3);
  const spacing = Math.min(width, height) * .072;
  for (let row = 0, index = 0; row < rows; row++) {
    const y = ((row + .5) / rows - .58) * height;
    for (let col = 0; col < columns; col++, index += 3) {
      const x = ((col + .5) / columns - .69) * width;
      const radius = Math.hypot(x, y);
      const ring = radius / spacing;
      const band = (ring - Math.round(ring)) / .19;
      const depth = Math.exp(-(band * band));
      const slope = .23 * band * depth / Math.max(1, radius);
      relief[index] = slope * x;
      relief[index + 1] = slope * y;
      relief[index + 2] = depth;
    }
  }
  return relief;
}

export function createLighting(width, height, maxPixels = 14_000) {
  const scale = Math.min(1, Math.sqrt(maxPixels / (width * height)));
  const columns = Math.max(1, Math.round(width * scale));
  const rows = Math.max(1, Math.round(height * scale));
  const metal = createMap(columns, rows);
  const foil = createMap(columns, rows);
  const engravings = new Map();
  let goldRelief;

  return {
    metal: metal.canvas,
    foil: foil.canvas,
    pixels: columns * rows,
    update(pitch, yaw, { brush: brushAngle, motif, engraving }) {
      const cosX = Math.cos(pitch), sinX = Math.sin(pitch);
      const cosY = Math.cos(yaw), sinY = Math.sin(yaw);
      const eye = cardSpace(CAMERA, cosX, sinX, cosY, sinY);
      const key = cardSpace(KEY_LIGHT, cosX, sinX, cosY, sinY);
      const fill = cardSpace(FILL_LIGHT, cosX, sinX, cosY, sinY);
      const cosBrush = Math.cos(brushAngle), sinBrush = Math.sin(brushAngle);
      const angle = clamp((Math.hypot(pitch, yaw) - .025) / .25);
      const foilStrength = angle * angle * (3 - 2 * angle);
      const metalStrength = .25 + foilStrength * .75;
      const metalPixels = metal.image.data;
      const foilPixels = foil.image.data;
      if (motif && !engravings.has(motif)) engravings.set(motif, createEngraving(motif, columns, rows));
      const grooves = engravings.get(motif);
      const isGold = engraving === 'concentric';
      if (isGold) goldRelief ??= createConcentricRelief(width, height, columns, rows);

      for (let row = 0, pixel = 0, reliefIndex = 0; row < rows; row++) {
        const y = (row + .5) / rows - .5;
        for (let col = 0; col < columns; col++, pixel += 4, reliefIndex += 3) {
          const x = ((col + .5) / columns - .5) * width / height;
          // Opposite sides of each groove turn the reflection in opposite directions.
          const slopeX = isGold ? goldRelief[reliefIndex] : 0;
          const slopeY = isGold ? goldRelief[reliefIndex + 1] : 0;
          const along = slopeX * cosBrush + slopeY * sinBrush;
          const across = slopeY * cosBrush - slopeX * sinBrush;
          const floor = isGold ? 1 - .80 * goldRelief[reliefIndex + 2] : 1;
          const vx = eye[0] - x, vy = eye[1] - y;
          const viewScale = 1 / Math.sqrt(vx * vx + vy * vy + eye[2] * eye[2]);
          const viewX = vx * viewScale, viewY = vy * viewScale, viewZ = eye[2] * viewScale;

          const kx = key[0] - x, ky = key[1] - y;
          const keyScale = 1 / Math.sqrt(kx * kx + ky * ky + key[2] * key[2]);
          const khx = viewX + kx * keyScale, khy = viewY + ky * keyScale;
          const keyDepth = viewZ + key[2] * keyScale;
          const keyAlong = (khx * cosBrush + khy * sinBrush) / keyDepth - along;
          const keyAcross = (khy * cosBrush - khx * sinBrush) / keyDepth - across;

          const fx = fill[0] - x, fy = fill[1] - y;
          const fillScale = 1 / Math.sqrt(fx * fx + fy * fy + fill[2] * fill[2]);
          const fhx = viewX + fx * fillScale, fhy = viewY + fy * fillScale;
          const fillDepth = viewZ + fill[2] * fillScale;
          const fillAlong = (fhx * cosBrush + fhy * sinBrush) / fillDepth - along;
          const fillAcross = (fhy * cosBrush - fhx * sinBrush) / fillDepth - across;

          // Wider roughness along the brush stretches the reflected light into a band.
          const keySpec = Math.exp(-((keyAlong / .34) ** 2) - (keyAcross / .065) ** 2);
          const fillSpec = Math.exp(-((fillAlong / .30) ** 2) - (fillAcross / .10) ** 2);
          metalPixels[pixel] = isGold ? 255 : 202 + 53 * keySpec;
          metalPixels[pixel + 1] = isGold ? 240 + 11 * keySpec : 218 + 27 * keySpec;
          metalPixels[pixel + 2] = isGold ? 154 + 48 * keySpec : 240;
          const goldBounce = isGold ? .21 + .61 * Math.max(0, slopeX - slopeY) : 0;
          metalPixels[pixel + 3] = 255 * floor * clamp(goldBounce + metalStrength * (.73 * keySpec + .33 * fillSpec));

          const diffracted = Math.exp(-((keyAlong / .53) ** 2) - ((keyAcross - .045) / .22) ** 2);
          const bounce = Math.exp(-((fillAlong / .51) ** 2) - ((fillAcross + .055) / .20) ** 2);
          let diffraction = .045 + .60 * diffracted + .33 * bounce;
          let phase = 2.2 * keyAcross + .58 * keyAlong + .36;
          const relief = grooves ? grooves[pixel + 3] / 255 : 0;
          if (relief > 0) {
            const left = col > 0 ? pixel - 4 : pixel;
            const right = col < columns - 1 ? pixel + 4 : pixel;
            const above = row > 0 ? pixel - columns * 4 : pixel;
            const below = row < rows - 1 ? pixel + columns * 4 : pixel;
            const slopeX = (grooves[right + 3] - grooves[left + 3]) / 255;
            const slopeY = (grooves[below + 3] - grooves[above + 3]) / 255;
            const bevel = .16 * (slopeY * cosBrush - slopeX * sinBrush);
            const keyFacet = Math.exp(-((keyAlong / .64) ** 2) - ((keyAcross - .075 - bevel) / .105) ** 2);
            const fillFacet = Math.exp(-((fillAlong / .58) ** 2) - ((fillAcross + .085 + bevel) / .097) ** 2);
            const sheen = relief * (.85 * keyFacet + .60 * fillFacet);
            diffraction += sheen * .93;
            phase += sheen * (.31 + bevel) + bevel * keyFacet;
          }
          const spectrumIndex = Math.floor((phase - Math.floor(phase)) * SPECTRUM.length) % SPECTRUM.length;
          const [red, green, blue] = SPECTRUM[spectrumIndex];
          foilPixels[pixel] = isGold ? 225 + red * .11 : red;
          foilPixels[pixel + 1] = isGold ? 191 + green * .17 : green;
          foilPixels[pixel + 2] = isGold ? 77 + blue * .23 : blue;
          foilPixels[pixel + 3] = 255 * floor * foilStrength * clamp(diffraction * 1.29);
        }
      }
      metal.context.putImageData(metal.image, 0, 0);
      foil.context.putImageData(foil.image, 0, 0);
      return foilStrength;
    },
  };
}
