/** Señales de contenido restringido para el control parental. */
import allow from './parentalAllow.json';

// La saga La Biblia nunca se oculta (la misma lista usa el servidor).
const ALLOWED = { movie: new Set(allow.movie), tv: new Set(allow.tv) };

export function isParentalAllowed(id, media) {
  return Boolean(ALLOWED[media === 'tv' ? 'tv' : 'movie']?.has(Number(id)));
}

// Debe coincidir con MATURE_CERTIFICATIONS del servidor. Colombia, México y
// España mandan: una R estadounidense no convierte a Amélie en cine para
// adultos cuando en México es «B».
const MATURE_CERTIFICATIONS = new Set([
  'R',
  'NC-17',
  'TV-MA',
  'X',
  '18',
  '18+',
  'A18',
  'B18',
  'C18',
  'D18',
  'E18',
  'VM18',
  'C',
  'D',
]);

/**
 * El servidor ya oculta estos títulos de los listados; esto evita que una URL
 * directa abra la ficha o el reproductor.
 */
export function isRestrictedTitle(detail, item) {
  const id = detail?.id ?? item?.id;
  const media = detail?.kind ?? item?.media ?? item?.kind;
  if (id != null && isParentalAllowed(id, media)) return false;
  if (detail?.adult || item?.adult) return true;
  const genres = detail?.genre_ids ?? item?.genre_ids ?? [];
  if (Array.isArray(genres) && genres.includes(27)) return true;
  const cert = String(detail?.certification || '').trim().toUpperCase();
  if (!cert) return false;
  if (MATURE_CERTIFICATIONS.has(cert)) return true;
  const numeric = cert.match(/^\+?\s*(\d{1,2})\s*\+?$/);
  return Boolean(numeric && Number(numeric[1]) >= 18);
}
