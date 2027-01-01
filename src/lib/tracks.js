/** Elección de pistas de audio y subtítulos por idioma. */

const ISO3 = {
  spa: 'es', eng: 'en', fra: 'fr', fre: 'fr', deu: 'de', ger: 'de', por: 'pt', ita: 'it', jpn: 'ja', kor: 'ko',
};
const LATIN = /lat|419|mex|\bmx\b/i;
const CASTILIAN = /cast|espa[nñ]a|spain|es-es/i;

const family = lang => {
  const head = String(lang || '').toLowerCase().split(/[^a-z]/)[0];
  return ISO3[head] || head;
};

/**
 * Índice de la pista en `lang`, o -1 si ninguna lo dice (se deja la del vídeo).
 * Entre latino y castellano manda la que lo declare.
 */
export function pickTrack(tracks, lang) {
  const want = family(lang);
  if (!want) return -1;
  const same = (tracks || []).map((track, index) => ({ track, index })).filter(({ track }) => family(track.lang) === want);
  if (want === 'es' && same.length > 1) {
    const [mine, other] = lang === 'es-ES' ? [CASTILIAN, LATIN] : [LATIN, CASTILIAN];
    const text = ({ track }) => `${track.name || ''} ${track.lang}`;
    const exact = same.find(row => mine.test(text(row))) || same.find(row => !other.test(text(row)));
    if (exact) return exact.index;
  }
  return same[0]?.index ?? -1;
}

/** El mejor subtítulo de la lista en `lang`: variante exacta, no automático y más descargado. */
export function pickSubtitle(subs, lang) {
  const want = String(lang || '').toLowerCase();
  const score = sub =>
    (String(sub.language).toLowerCase() === want ? 4 : 0) +
    (sub.ai_translated || sub.machine_translated ? 0 : 2) +
    (sub.hearing_impaired ? 0 : 1) +
    // Ya está en el servidor: sale al momento y no gasta el cupo diario.
    (sub.saved ? 1 : 0);
  return (subs || [])
    .filter(sub => family(sub.language) === family(want))
    .reduce((best, sub) => (!best || score(sub) > score(best) ? sub : best), null);
}
