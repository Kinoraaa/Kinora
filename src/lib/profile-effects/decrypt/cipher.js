export const CELL_WIDTH = 7;
export const CELL_HEIGHT = 10;
// Terminal: ruido tenue, hexadecimal y katakana de media anchura para lo más brillante.
export const GLYPHS = ['.:-=_', '0123456789ABCDEF', 'ｱｲｳｴｶｷｸｺｻｼｽﾀﾁﾂﾃﾅﾆﾇﾊﾋﾌﾎﾏﾐﾑﾒﾓﾗﾘﾙﾚ01#$%&'];
const BACKGROUND = '#010805';
const PROFILE_TEXT = '.profile__name, .profile__handle, .profile__stats, .profile__section, .profile__bio, .profile__recent li, .profile__privnote, .profile__soon, .profile__link, .profile__chip, .profile__history-text, .profile__btn';
// Bloques que no son texto (imágenes, medallas, pósters): se dibujan como marcos ASCII.
const PROFILE_BOXES = '.profile__avatar, .profile__banner-image, .ach-medal, .profile__favs li > button:first-child, .profile__history-thumb';
const clamp = value => Math.max(0, Math.min(1, value));

/** Rectángulo visible del elemento dentro de sus contenedores con scroll (o null). */
function visibleClip(element, root, frame) {
  let left = -Infinity;
  let top = -Infinity;
  let right = Infinity;
  let bottom = Infinity;
  for (let node = element.parentElement; node && node !== root; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (style.overflowX === 'visible' && style.overflowY === 'visible') continue;
    const box = node.getBoundingClientRect();
    left = Math.max(left, box.left);
    top = Math.max(top, box.top);
    right = Math.min(right, box.right);
    bottom = Math.min(bottom, box.bottom);
  }
  if (right <= left || bottom <= top) return null;
  return {
    x: Math.max(0, left - frame.left),
    y: Math.max(0, top - frame.top),
    right: Math.min(frame.width, right - frame.left),
    bottom: Math.min(frame.height, bottom - frame.top),
  };
}

export function hash(value) {
  value = Math.imul(value ^ (value >>> 16), 0x45d9f3b);
  value = Math.imul(value ^ (value >>> 16), 0x45d9f3b);
  return ((value ^ (value >>> 16)) >>> 0) / 4294967296;
}

function traceBox(outlines, box, columns, rows, tone, clip) {
  const left = Math.max(0, Math.ceil(box.x / CELL_WIDTH - .5));
  const right = Math.min(columns - 1, Math.floor((box.x + box.width) / CELL_WIDTH - .5));
  const top = Math.max(0, Math.ceil(box.y / CELL_HEIGHT - .5));
  const bottom = Math.min(rows - 1, Math.floor((box.y + box.height) / CELL_HEIGHT - .5));
  if (right <= left || bottom <= top) return;
  const inside = (col, row) => !clip || (
    (col + .5) * CELL_WIDTH >= clip.x && (col + .5) * CELL_WIDTH <= clip.right
    && (row + .5) * CELL_HEIGHT >= clip.y && (row + .5) * CELL_HEIGHT <= clip.bottom
  );
  const set = (col, row, glyph) => {
    if (inside(col, row)) outlines.set(row * columns + col, { glyph, tone });
  };

  for (let col = left; col <= right; col++) {
    const glyph = col === left || col === right ? '+' : '-';
    set(col, top, glyph);
    set(col, bottom, glyph);
  }
  for (let row = top + 1; row < bottom; row++) {
    set(left, row, '|');
    set(right, row, '|');
  }
}

function sampleText(context, element, range, frame) {
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent.trim();
    if (!text || node.parentElement.closest('.md__spoiler:not(.is-shown)')) continue;
    const style = getComputedStyle(node.parentElement);
    range.selectNodeContents(node);
    const lines = Array.from(range.getClientRects()).filter(rect => rect.width > 0);
    context.fillStyle = style.color === 'rgba(0, 0, 0, 0)' ? '#edf4ff' : style.color;
    if (lines.length === 1) {
      const [rect] = lines;
      context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      context.textBaseline = 'middle';
      context.fillText(text, rect.left - frame.left, rect.top - frame.top + rect.height / 2, rect.width);
    } else {
      for (const rect of lines) {
        const height = Math.min(5, rect.height * .34);
        context.fillRect(rect.left - frame.left, rect.top - frame.top + (rect.height - height) / 2, rect.width, height);
      }
    }
  }
}

export function samplePanel(panel, canvas, buffer, context) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return null;
  buffer.width = width;
  buffer.height = height;
  const frame = canvas.getBoundingClientRect();
  context.fillStyle = getComputedStyle(panel).backgroundColor;
  context.fillRect(0, 0, width, height);
  const range = document.createRange();
  const columns = Math.ceil(width / CELL_WIDTH);
  const rows = Math.ceil(height / CELL_HEIGHT);
  const outlines = new Map();

  const glow = getComputedStyle(panel).getPropertyValue('--decrypt-glow').trim() || '#00ff41';
  for (const element of panel.querySelectorAll(PROFILE_BOXES)) {
    const rect = element.getBoundingClientRect();
    const clip = visibleClip(element, panel, frame);
    if (!clip || !rect.width || !rect.height) continue;
    const box = { x: rect.left - frame.left, y: rect.top - frame.top, width: rect.width, height: rect.height };
    traceBox(outlines, box, columns, rows, `color-mix(in srgb, ${glow} 70%, white)`, clip);
  }

  for (const element of panel.querySelectorAll(PROFILE_TEXT)) {
    // Un elemento dentro de otro de la lista ya se dibujó con su padre.
    if (element.parentElement?.closest(PROFILE_TEXT) && !element.matches('.profile__recent li')) continue;
    const clip = visibleClip(element, panel, frame);
    if (!clip) continue;
    context.save();
    context.beginPath();
    context.rect(clip.x, clip.y, clip.right - clip.x, clip.bottom - clip.y);
    context.clip();
    if (element.matches('.profile__recent li')) {
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      const box = { x: rect.left - frame.left, y: rect.top - frame.top, width: rect.width, height: rect.height };
      const border = style.borderTopStyle !== 'none' && parseFloat(style.borderTopWidth) > 0;
      const radius = parseFloat(style.borderTopLeftRadius) || 0;
      context.beginPath();
      if (context.roundRect) context.roundRect(box.x, box.y, box.width, box.height, radius);
      else context.rect(box.x, box.y, box.width, box.height);
      context.fillStyle = style.backgroundColor;
      context.fill();
      if (border) {
        context.lineWidth = parseFloat(style.borderTopWidth);
        context.strokeStyle = style.borderTopColor;
        context.stroke();
      }
      if (border || style.backgroundColor !== 'rgba(0, 0, 0, 0)') {
        const tint = border ? style.borderTopColor : style.backgroundColor;
        traceBox(outlines, box, columns, rows, `color-mix(in srgb, ${tint} 67%, white)`, clip);
      }
    }

    sampleText(context, element, range, frame);
    context.restore();
  }

  const pixels = context.getImageData(0, 0, width, height).data;
  const cells = [];
  const changingCells = [];
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < columns; col++) {
      const left = col * CELL_WIDTH;
      const top = row * CELL_HEIGHT;
      const x = left + CELL_WIDTH / 2;
      const y = top + CELL_HEIGHT / 2;
      const outline = outlines.get(row * columns + col);
      if (outline) {
        cells.push({ x, y, ...outline, opacity: .61 });
        continue;
      }
      let red = 0;
      let green = 0;
      let blue = 0;
      let peak = 0;
      let peakOffset = 0;
      let samples = 0;
      for (let py = top; py < Math.min(top + CELL_HEIGHT, height); py += 2) {
        for (let px = left; px < Math.min(left + CELL_WIDTH, width); px += 2) {
          const offset = (py * width + px) * 4;
          red += pixels[offset];
          green += pixels[offset + 1];
          blue += pixels[offset + 2];
          const luma = pixels[offset] * .21 + pixels[offset + 1] * .72 + pixels[offset + 2] * .07;
          const score = .72 * luma + .28 * Math.max(pixels[offset], pixels[offset + 1], pixels[offset + 2]);
          if (score > peak) {
            peak = score;
            peakOffset = offset;
          }
          samples++;
        }
      }

      const average = [red / samples, green / samples, blue / samples];
      const mean = average[0] * .21 + average[1] * .72 + average[2] * .07;
      const meanScore = .72 * mean + .28 * Math.max(...average);
      const contrast = peak - meanScore;
      const signal = clamp((mean - 16) / 135 + contrast / 235);
      const seed = (row + 1) * 1031 + col + 1;
      const grain = hash(seed);
      if (signal < .06 && grain < .76) continue;
      const textWeight = clamp((contrast - 8) / 78);
      const color = average.map((channel, index) => channel + (pixels[peakOffset + index] - channel) * textWeight);
      const gain = Math.max(1, 122 / Math.max(1, ...color));
      const tone = `rgb(${color.map(channel => Math.round(channel * gain)).join(' ')})`;
      const group = GLYPHS[signal > .53 ? 2 : signal > .16 ? 1 : 0];
      const cell = {
        x, y, tone,
        glyph: group[Math.floor(hash(seed + 73) * group.length)],
        opacity: clamp(.075 + signal * .82 + grain * .14),
      };
      if (hash(seed + 211) < .37) {
        cell.animation = { group, seed };
        changingCells.push(cell);
      }
      cells.push(cell);
    }
  }

  return { width, height, cells, changingCells, pixels };
}

export function setupGlyphContext(context, densityX, densityY) {
  context.setTransform(densityX, 0, 0, densityY, 0, 0);
  context.font = '9px "Cascadia Mono", Consolas, monospace';
  context.textAlign = 'center';
  context.textBaseline = 'middle';
}

function drawGlyph(context, cell, color, glyph = cell.glyph) {
  context.fillStyle = color ?? cell.tone;
  context.globalAlpha = cell.opacity;
  context.fillText(glyph, cell.x, cell.y);
}

export function paintCipherLayer(layer, glyphs, scene, color, density) {
  const { width, height, cells } = scene;
  layer.width = glyphs.width = Math.round(width * density);
  layer.height = glyphs.height = Math.round(height * density);
  const glyphContext = glyphs.getContext('2d');
  const context = layer.getContext('2d');
  setupGlyphContext(glyphContext, glyphs.width / width, glyphs.height / height);
  for (const cell of cells) drawGlyph(glyphContext, cell, color);

  context.fillStyle = BACKGROUND;
  context.globalAlpha = .96;
  context.fillRect(0, 0, layer.width, layer.height);
  // Halo de fósforo: una copia desenfocada debajo de los glifos nítidos.
  context.filter = `blur(${2.4 * density}px)`;
  context.globalAlpha = .9;
  context.drawImage(glyphs, 0, 0);
  context.filter = 'none';
  setupGlyphContext(context, layer.width / width, layer.height / height);
  for (const cell of cells) {
    if (!cell.animation) drawGlyph(context, cell, color);
  }
}

export function paintChangingGlyphs(context, scene, color, tick) {
  const { width, height, changingCells } = scene;
  const { canvas } = context;
  setupGlyphContext(context, canvas.width / width, canvas.height / height);
  context.clearRect(0, 0, width, height);
  for (const cell of changingCells) {
    const { group, seed } = cell.animation;
    const step = Math.floor((tick + seed % 3) / 3);
    const glyph = group[Math.floor(hash(seed + 73 + step * 161) * group.length)];
    drawGlyph(context, cell, color, glyph);
  }
}
