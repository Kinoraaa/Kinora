/** Calidades que ofrece un video o un canal (niveles de hls.js) y la elegida para los canales. */
const KEY = 'kinora:tv-quality';

const nameOf = level => (level.height ? `${level.height}p` : `${(level.bitrate / 1e6).toFixed(1)} Mbps`);

/** De mayor a menor y sin repetir. Un nivel sin datos no se lista: salía como «0k» y se leía «OK». */
export function qualityOptions(levels = []) {
  const byLabel = new Map();
  levels.forEach(({ height = 0, bitrate = 0 }, level) => {
    if (!height && !bitrate) return;
    const label = nameOf({ height, bitrate });
    const previous = byLabel.get(label);
    if (!previous || bitrate > previous.bitrate) byLabel.set(label, { label, level, height, bitrate });
  });
  return [...byLabel.values()].sort((a, b) => b.height - a.height || b.bitrate - a.bitrate);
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
