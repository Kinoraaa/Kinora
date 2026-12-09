// Algunos orígenes reempaquetan fMP4 con el tfdt de cada segmento desfasado
// unos fotogramas y con GOP que cruzan segmentos (no empiezan en keyframe).
// Si un segmento empieza un poco antes o después de donde acabó el anterior,
// Chrome lo trata como discontinuidad y descarta video hasta el siguiente
// keyframe: deja huecos de 1-4 s y el reproductor se detiene en cada uno.
// Encadenamos el tfdt al final del segmento previo cuando el desfase es pequeño.

const MAX_SHIFT_FRAMES = 8;
const CONTAINER = new Set(['moof', 'traf']);
const TOP_LEVEL = new Set(['styp', 'ftyp', 'sidx', 'moof', 'mdat', 'emsg', 'prft', 'free', 'skip']);

function boxType(view, at) {
  return String.fromCharCode(view.getUint8(at + 4), view.getUint8(at + 5), view.getUint8(at + 6), view.getUint8(at + 7));
}

function walk(view, start, end, visit) {
  for (let at = start; at + 8 <= end;) {
    let size = view.getUint32(at);
    let header = 8;
    if (size === 1) {
      if (at + 16 > end) return false;
      size = Number(view.getBigUint64(at + 8));
      header = 16;
    }
    if (size < header || at + size > end) return false;
    const type = boxType(view, at);
    if (visit(type, at + header, at + size) === false) return false;
    if (CONTAINER.has(type) && !walk(view, at + header, at + size, visit)) return false;
    at += size;
  }
  return true;
}

function readTraf(view, start, end) {
  const traf = { id: null, tfdt: null, at: -1, version: 0, duration: 0, step: 0, firstSync: true };
  let defaultDuration = 0;
  let defaultFlags = null;
  let known = true;
  let firstSample = true;
  walk(view, start, end, (type, at) => {
    if (type === 'tfhd') {
      const flags = view.getUint32(at) & 0xffffff;
      traf.id = view.getUint32(at + 4);
      let q = at + 8;
      if (flags & 0x01) q += 8;
      if (flags & 0x02) q += 4;
      if (flags & 0x08) { defaultDuration = view.getUint32(q); q += 4; }
      if (flags & 0x10) q += 4;
      if (flags & 0x20) defaultFlags = view.getUint32(q);
    } else if (type === 'tfdt') {
      traf.version = view.getUint8(at);
      traf.at = at + 4;
      traf.tfdt = traf.version === 1 ? Number(view.getBigUint64(at + 4)) : view.getUint32(at + 4);
    } else if (type === 'trun') {
      const flags = view.getUint32(at) & 0xffffff;
      const count = view.getUint32(at + 4);
      let q = at + 8;
      if (flags & 0x01) q += 4;
      let firstFlags = null;
      if (flags & 0x04) { firstFlags = view.getUint32(q); q += 4; }
      for (let i = 0; i < count; i += 1) {
        let duration = defaultDuration;
        let sampleFlags = defaultFlags;
        if (flags & 0x100) { duration = view.getUint32(q); q += 4; }
        if (flags & 0x200) q += 4;
        if (flags & 0x400) { sampleFlags = view.getUint32(q); q += 4; }
        if (flags & 0x800) q += 4;
        if (firstSample) {
          const used = i === 0 && firstFlags !== null ? firstFlags : sampleFlags;
          // sample_is_non_sync_sample. Sin flags no sabemos: no tocamos el segmento.
          traf.firstSync = used === null || !(used & 0x10000);
          firstSample = false;
        }
        if (!duration) known = false;
        traf.duration += duration;
        traf.step = Math.max(traf.step, duration);
      }
    }
    return true;
  });
  return traf.id !== null && traf.tfdt !== null && known ? traf : null;
}

export function readTracks(buffer) {
  if (!(buffer instanceof ArrayBuffer) || buffer.byteLength < 16) return null;
  const view = new DataView(buffer);
  if (!TOP_LEVEL.has(boxType(view, 0))) return null;
  const tracks = new Map();
  let valid = true;
  const ok = walk(view, 0, buffer.byteLength, (type, start, end) => {
    if (type !== 'traf') return true;
    const traf = readTraf(view, start, end);
    if (!traf) {
      valid = false;
      return false;
    }
    if (!tracks.has(traf.id)) tracks.set(traf.id, []);
    tracks.get(traf.id).push(traf);
    return true;
  });
  return ok && valid && tracks.size ? { view, tracks } : null;
}

function writeTfdt(view, traf, value) {
  if (traf.version === 1) view.setBigUint64(traf.at, BigInt(value));
  else view.setUint32(traf.at, value);
}

export function createContinuity() {
  const last = new Map();
  return (stream, sn, cc, buffer) => {
    if (!Number.isFinite(sn)) return 0;
    const parsed = readTracks(buffer);
    if (!parsed) return 0;
    let shifted = 0;
    for (const [id, trafs] of parsed.tracks) {
      const key = `${stream}:${id}`;
      const prev = last.get(key);
      const first = trafs[0];
      let delta = 0;
      if (prev && prev.sn === sn - 1 && prev.cc === cc && !first.firstSync) {
        const offset = prev.end - first.tfdt;
        const limit = Math.max(prev.step, first.step) * MAX_SHIFT_FRAMES;
        if (offset !== 0 && Math.abs(offset) <= limit && trafs.every(t => t.tfdt + offset >= 0
            && (t.version === 1 || t.tfdt + offset <= 0xffffffff))) {
          delta = offset;
        }
      }
      if (delta) {
        trafs.forEach(traf => writeTfdt(parsed.view, traf, traf.tfdt + delta));
        shifted += 1;
      }
      const tail = trafs[trafs.length - 1];
      last.set(key, { sn, cc, end: tail.tfdt + delta + tail.duration, step: first.step });
    }
    return shifted;
  };
}

// Envuelve el loader de fragmentos de hls.js para alinear cada segmento antes de remuxarlo.
export function continuityLoader(Base) {
  const align = createContinuity();
  return class ContinuityLoader extends Base {
    load(context, config, callbacks) {
      const frag = context?.frag;
      if (!frag || !Number.isFinite(frag.sn) || frag.encrypted) {
        super.load(context, config, callbacks);
        return;
      }
      super.load(context, config, {
        ...callbacks,
        onSuccess: (response, stats, ctx, details) => {
          try {
            align(frag.type || 'main', frag.sn, frag.cc, response?.data);
          } catch {
            /* segmento sin tocar */
          }
          callbacks.onSuccess(response, stats, ctx, details);
        },
      });
    }
  };
}
