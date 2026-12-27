// Reparto de la primera fila de la ficha (TitleView.jsx). Se decide con el ancho real, lo que
// ocupa la sinopsis y cuántas temporadas hay, para que ningún panel quede con un hueco dentro.

const GAP = 14;
const CHAR = 7.9; // ancho medio de una letra, contando lo que se pierde al partir renglones
const SQUARE = 324; // caja del anuncio de 300×250
export const STRIP = 752; // caja del anuncio de 728×90
const SLIM = 420; // ancho cómodo de lectura
const TALL = 195;
const WIDE = 240;
const WIDEST = 540;
const FULL_LINES = 7; // renglones que llenan un panel de 292 px
const MAX_LINES = 8; // los que se ven sin desplazar

/** Renglones que ocupa un texto a 15 px. Las letras de chino, japonés o coreano valen por dos. */
export function textLines(text, width) {
  let units = 0;
  for (const char of String(text || '')) units += char.codePointAt(0) > 0x2e7f ? 2 : 1;
  return Math.ceil((units * CHAR) / Math.max(1, width - 52));
}

/** Columnas posibles para las temporadas al lado de otros paneles, de la mejor a la más estrecha. */
function seasonOptions(count) {
  if (!count) return [{ cols: 0, width: 0 }];
  // Hasta tres van como portadas en una fila; si no caben, una encima de otra.
  if (count <= 3) return [...new Set([count, 1])].map(cols => ({ cols, width: 48 + cols * 158 }));
  const columns = count === 4 ? [2] : [3, 2];
  return columns.map(cols => ({ cols, width: 48 + cols * 135 }));
}

/** Lo que cada temporada ocupa de 12 columnas: la última fila se reparte entre las que queden. */
export function seasonSpans(count, cols) {
  const last = count % cols || cols;
  return Array.from({ length: count }, (_, index) => {
    const place = index - (count - last);
    if (place < 0) return 12 / cols;
    return Math.floor(12 / last) + (place < 12 % last ? 1 : 0);
  });
}

function stackedColumns(count, width) {
  const fit = [6, 4, 3, 2, 1].filter(cols => cols <= Math.max(1, Math.floor((width - 48) / 140)) && cols <= count);
  // Mejor con la última fila completa; si no, que al menos no quede una sola.
  return fit.find(cols => count % cols === 0 && count / cols <= 3)
    ?? fit.find(cols => count % cols > 1 && count / cols <= 3) ?? fit[0] ?? 1;
}

function pickShapes(space) {
  if (space >= WIDE + GAP + TALL) return ['wide', 'tall'];
  if (space >= WIDE) return ['wide'];
  return space >= TALL ? ['tall'] : [];
}

/**
 * - `side`: sinopsis | temporadas | anuncio cuadrado | sugeridas. Solo si el texto llena su panel.
 * - `strip`: la sinopsis encima del anuncio alargado y, al lado, temporadas y sugeridas.
 * - `stack`: todo a lo ancho, uno debajo de otro, con el anuncio alargado.
 */
export function firstRow({ width, text = '', seasons = 0, related = true, ad = true }) {
  const options = seasonOptions(seasons);
  const square = ad ? SQUARE + GAP : 0;
  const picksFor = space => (related ? pickShapes(space) : []);

  if (width >= 860) {
    for (const { cols, width: panel } of options) {
      const room = width - square - (panel ? panel + GAP : 0);
      let picks = picksFor(room - SLIM - GAP);
      let synopsis = picks.length ? SLIM : room;
      if (synopsis < 300) continue;
      // Un texto largo se ensancha mientras no le quite el sitio a una sugerida.
      while (picks.length && synopsis < WIDEST && textLines(text, synopsis) > MAX_LINES
        && picksFor(room - synopsis - 20 - GAP).length === picks.length) synopsis += 20;
      if (picks.length) picks = picksFor(room - synopsis - GAP);
      const full = textLines(text, synopsis) >= FULL_LINES;
      // Sin anuncio no hay nada que obligue a esa altura: la fila se hace más baja.
      if (full || (!ad && (picks.length || panel))) return { mode: 'side', cols, panel, picks, synopsis, low: !full };
    }
    for (const { cols, width: panel } of ad ? options : []) {
      const room = width - STRIP - GAP - panel;
      if (room < 0) continue;
      const picks = picksFor(panel ? room - GAP : room);
      if (panel || picks.length) return { mode: 'strip', cols, panel, picks, low: false };
    }
  }
  return {
    mode: 'stack',
    cols: seasons ? stackedColumns(seasons, width) : 0,
    panel: 0,
    // Junto al anuncio alargado cabe una película si sobra sitio.
    picks: ad && related && width >= STRIP + GAP + 170 ? ['bill'] : [],
    low: false
  };
}
