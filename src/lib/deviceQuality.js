/**
 * Qué calidades mueve este equipo sin tirones, según el navegador (Media Capabilities).
 * Solo limita la calidad automática: a mano se puede elegir cualquiera.
 */
import { standardHeight } from './qualityLevels.js';

// De 480p para abajo no se pregunta: siempre tiene que quedar algo que ver.
const SAFE_HEIGHT = 480;
// Perfil de H.264 y velocidad habituales de cada calidad, para cuando el video no lo dice.
const USUAL = [
  { height: 2160, codec: 'avc1.640033', bitrate: 16e6 },
  { height: 1440, codec: 'avc1.640032', bitrate: 10e6 },
  { height: 1080, codec: 'avc1.640028', bitrate: 6e6 },
  { height: 720, codec: 'avc1.64001f', bitrate: 3e6 }
];

const askBrowser = config => globalThis.navigator?.mediaCapabilities?.decodingInfo(config);

/** false solo si el navegador asegura que no puede; ante la duda, sí. */
async function runsSmooth({ width = 0, height = 0, bitrate = 0, frameRate = 0, videoCodec = '' }, ask) {
  const size = standardHeight(width, height);
  if (size <= SAFE_HEIGHT) return true;
  const usual = USUAL.find(row => size >= row.height) || USUAL.at(-1);
  try {
    const info = await ask({
      type: 'media-source',
      video: {
        contentType: `video/mp4; codecs="${videoCodec || usual.codec}"`,
        width: width || Math.round(size * 16 / 9),
        height: height || size,
        bitrate: Math.round(bitrate) || usual.bitrate,
        framerate: frameRate || 30
      }
    });
    return !info || (info.supported !== false && info.smooth !== false);
  } catch {
    return true;
  }
}

/** La mejor calidad de la lista (de menor a mayor) que el equipo mueve bien, o null si puede con todas. */
export async function smoothTop(levels, ask = askBrowser) {
  const smooth = await Promise.all(levels.map(level => runsSmooth(level, ask)));
  const top = smooth.lastIndexOf(true);
  return top === levels.length - 1 ? null : levels[Math.max(top, 0)];
}

/** Altura máxima que el equipo mueve bien en H.264, o 0 si puede con todas. */
export async function smoothHeight(ask = askBrowser) {
  const ladder = [{ height: SAFE_HEIGHT }, ...USUAL.map(({ height }) => ({ height })).reverse()];
  return (await smoothTop(ladder, ask))?.height || 0;
}

/**
 * La fuente, empezando por una calidad que el equipo mueva bien cuando vienen en enlaces
 * aparte. La de siempre queda en el menú.
 */
export function fitDevice(entry, max) {
  if (!max || !entry?.qualities?.length || !(entry.height > max)) return entry;
  const fits = entry.qualities.filter(item => item.height <= max).sort((a, b) => b.height - a.height)[0];
  if (!fits) return entry;
  const { qualities, ...usual } = entry;
  return {
    ...entry, url: undefined, proxy_url: undefined, feedback: undefined, ...fits,
    qualities: [usual, ...qualities.filter(item => item !== fits)]
  };
}

/** hls.js recalcula solo el tope por tamaño de pantalla: así respeta también el del equipo. */
export function capController(Base, topLevel) {
  return class extends Base {
    getMaxLevel(index) {
      const top = topLevel();
      return super.getMaxLevel(top < 0 ? index : Math.min(index, top));
    }
  };
}
