/** Calidades que ofrece un video o un canal y la elegida para los canales. */
const KEY = 'kinora:tv-quality';
const LADDER = [2160, 1440, 1080, 720, 480, 360, 240, 144];

/** Escalón de una resolución real, igual que `streams/quality.py`: 1920×800 (cine) es 1080p. */
export function standardHeight(width = 0, height = 0) {
  const size = Math.max(height || 0, Math.round((width || 0) * 9 / 16));
  return size > 0 ? LADDER.find(step => size >= step * 0.9) || size : 0;
}

const nameOf = level => (level.height ? `${level.height}p` : `${(level.bitrate / 1e6).toFixed(1)} Mbps`);

/** De mayor a menor y sin repetir. Un nivel sin datos no se lista: salía como «0k» y se leía «OK». */
export function qualityOptions(levels = []) {
  const byLabel = new Map();
  levels.forEach(({ width = 0, height: real = 0, bitrate = 0 }, level) => {
    const height = standardHeight(width, real);
    if (!height && !bitrate) return;
    const label = nameOf({ height, bitrate });
    const previous = byLabel.get(label);
    if (!previous || bitrate > previous.bitrate) byLabel.set(label, { label, level, height, bitrate });
  });
  return [...byLabel.values()].sort((a, b) => b.height - a.height || b.bitrate - a.bitrate);
}

/** Niveles que pasan del tope, del último al primero para poder quitarlos. Siempre queda uno. */
export function levelsOver(levels = [], max = 0) {
  if (!max) return [];
  const over = levels.flatMap(({ width, height }, index) => (standardHeight(width, height) > max ? [index] : []));
  return over.length < levels.length ? over.reverse() : [];
}

/**
 * Calidades que el proveedor da en enlaces aparte (`qualities`), de mayor a menor.
 * Vacío si solo hay una: no hay nada que elegir.
 */
export function sourceOptions(entry) {
  if (!entry?.height || !entry.qualities?.length) return [];
  return [entry, ...entry.qualities]
    .map(({ height }) => ({ label: `${height}p`, height }))
    .sort((a, b) => b.height - a.height);
}

/** La fuente con el enlace de la calidad elegida; la misma si no la tiene. */
export function withQuality(entry, height) {
  const option = height && height !== entry?.height && entry?.qualities?.find(item => item.height === height);
  return option ? { ...entry, url: undefined, proxy_url: undefined, feedback: undefined, ...option, picked: true } : entry;
}

/** La elegida por la persona en este canal: la misma altura o, si no la hay, la siguiente más baja. */
export function preferredOption(options, height) {
  if (!height || options.length < 2) return null;
  const sized = options.filter(option => option.height);
  return sized.find(option => option.height <= height) || sized.at(-1) || null;
}

export function savedQuality() {
  try {
    return Number(window.localStorage.getItem(KEY)) || 0;
  } catch {
    return 0;
  }
}

export function saveQuality(height) {
  try {
    if (height) window.localStorage.setItem(KEY, String(height));
    else window.localStorage.removeItem(KEY);
  } catch {
    /* almacenamiento bloqueado: vale para este canal */
  }
}
