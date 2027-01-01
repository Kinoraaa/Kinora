const PROBE_TIMEOUT = 12_000;

const hostOf = url => {
  try {
    return new URL(url).hostname;
  } catch {
    return '';
  }
};

/** La dirección de `fresh` que equivale a la que sonaba (mismo camino, calidad y servidor), o null. */
export function renewedUrl(fresh, { entry, src }) {
  const viaProxy = Boolean(entry?.proxy_url) && src === entry.proxy_url;
  const urlOf = row => (viaProxy ? row.proxy_url : row.direct !== false && row.url) || null;
  const score = row => (row.height === entry?.height ? 2 : 0)
    + (!viaProxy && hostOf(row.url) === hostOf(entry?.url) ? 1 : 0);
  const rows = (fresh || []).filter(row => row.type === entry?.type && urlOf(row));
  if (!rows.length) return null;
  return urlOf(rows.reduce((best, row) => (score(row) > score(best) ? row : best)));
}

/** Empareja cada calidad en uso con la misma del enlace nuevo; null si no son las mismas. */
export function pairLevels(current, fresh) {
  if (current.length === 1 && fresh.length === 1) return [fresh[0]];
  const pairs = current.map(level => fresh.find(other => other.height === level.height && other.bitrate === level.bitrate));
  return pairs.length && pairs.every(Boolean) ? pairs : null;
}

/**
 * Cambia un enlace caducado sin tocar lo ya descargado: el video sigue mientras tanto.
 * Devuelve false si el enlace nuevo no es el mismo archivo; entonces hay que recargar.
 */
export async function swapHlsLink(Hls, hls, src) {
  // Con el audio aparte, hls.js guarda otra lista que no se puede cambiar en marcha.
  if (hls.audioTracks?.length) return false;
  const probe = new Hls({ ...hls.userConfig, enableWorker: false, autoStartLoad: true, startFragPrefetch: false });
  try {
    const details = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('renew_timeout')), PROBE_TIMEOUT);
      probe.on(Hls.Events.LEVEL_LOADED, (_, data) => {
        clearTimeout(timer);
        resolve(data.details);
      });
      probe.on(Hls.Events.ERROR, (_, data) => {
        if (!data.fatal) return;
        clearTimeout(timer);
        reject(new Error(data.details));
      });
      probe.loadSource(src);
    });
    const known = hls.levels.find(level => level.details)?.details;
    const pairs = pairLevels(hls.levels, probe.levels);
    if (!known || !pairs || Math.abs(known.totalduration - details.totalduration) > 1) return false;
    hls.levels.forEach((level, index) => {
      level.url = [pairs[index].uri];
      // Sin su lista, hls.js la vuelve a pedir en la dirección nueva y sigue donde iba.
      level.details = undefined;
    });
    return true;
  } catch {
    return false;
  } finally {
    probe.destroy();
  }
}
