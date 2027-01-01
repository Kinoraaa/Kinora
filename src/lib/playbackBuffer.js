export const VOD_BUFFER_NORMAL = 28;
// Antes de pulsar «Reproducir»: lo justo para arrancar al instante.
export const VOD_BUFFER_IDLE = 12;
export const VOD_BUFFER_RESERVE = 52;

export function bufferedTrack(ranges, duration, position) {
  if (!Number.isFinite(duration) || duration <= 0 || !Number.isFinite(position)
      || position < 0 || position >= duration) return 'none';

  const percent = seconds => (Math.min(duration, Math.max(0, seconds)) / duration * 100).toFixed(3) + '%';
  // El progreso morado cubre el tramo ya visto. Solo se pinta el búfer
  // que continúa desde el cabezal, aunque el navegador conserve otros tramos.
  for (let i = 0; i < ranges.length; i += 1) {
    const start = ranges.start(i);
    const end = ranges.end(i);
    if (start > position) break;
    if (end <= position) continue;
    const from = percent(start);
    const to = percent(end);
    return 'linear-gradient(90deg, transparent ' + from + ', var(--sp-buffer-color) ' + from
      + ', var(--sp-buffer-color) ' + to + ', transparent ' + to + ')';
  }
  return 'none';
}

export function bufferedAhead(ranges, position, tolerance = 0) {
  for (let i = 0; i < ranges.length; i += 1) {
    if (ranges.start(i) > position + tolerance) break;
    const end = ranges.end(i);
    if (end > position) return end - position;
  }
  return 0;
}

const GAP_MAX = 5;
const GAP_RESERVE = 4;
// Un segmento que el origen ya no tiene (6-10 s) o un desfase del codificador.
const HOLE_MAX = 12;
const HOLE_EDGE = 0.3;

// El cabezal se quedó al final de un tramo y el siguiente empieza más adelante:
// hls.js solo salta huecos menores que maxBufferHole y se quedaba cargando con
// video ya descargado delante. Devuelve a dónde saltar, o null.
export function holeJumpTarget(ranges, position, maxGap = HOLE_MAX) {
  for (let i = 0; i < ranges.length; i += 1) {
    const start = ranges.start(i);
    const end = ranges.end(i);
    if (start <= position + 0.05 && end - position > HOLE_EDGE) return null;
    if (start > position) {
      return start - position <= maxGap && end - start >= 1 ? start + 0.05 : null;
    }
  }
  return null;
}

// Un canal que estuvo en pausa: el minuto donde quedó ya no existe y lo único que se
// descarga es lo de ahora. Devuelve un punto cercano al directo, o null si aún hay video.
export function liveResumeTarget(ranges, position) {
  const last = ranges.length - 1;
  if (last < 0 || bufferedAhead(ranges, position, HOLE_EDGE) > HOLE_EDGE) return null;
  const start = ranges.start(last);
  const end = ranges.end(last);
  if (start <= position + HOLE_EDGE || end - start < 1) return null;
  return Math.max(start + 0.05, end - 12);
}

// El cabezal está en un hueco y justo detrás ya hay video suficiente para arrancar.
export function landsAfterGap(ranges, position) {
  for (let i = 0; i < ranges.length; i += 1) {
    const start = ranges.start(i);
    const end = ranges.end(i);
    if (start <= position && end > position) return false;
    if (start > position) return start - position <= GAP_MAX && end - start >= GAP_RESERVE;
  }
  return false;
}

export function needsVodBufferReserve({ ahead, remaining, fragment, rate, recovering, ceiling }) {
  if (ahead >= remaining - 0.25) return false;
  const recoveredAt = Math.min(ceiling, VOD_BUFFER_RESERVE) * 0.8;
  // Restore the normal target only after rebuilding a usable cushion.
  if (recovering) return ahead < recoveredAt;
  const lowWater = Math.min(recoveredAt * 0.55, Math.max(6 * rate, Math.min(14, fragment * 1.5)));
  return ahead <= lowWater;
}
