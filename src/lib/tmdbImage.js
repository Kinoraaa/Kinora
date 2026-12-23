// La API entrega los pósters a 500 px. Decodificado, cada uno ocupa 1,5 MB de RAM
// aunque se vea a 24 px: aquí se pide el tamaño que de verdad se pinta.
const TMDB = /^(https:\/\/image\.tmdb\.org\/t\/p\/)w(\d+)(?=\/)/;

/** La misma imagen en otro ancho de TMDB (w92, w185, w342…); otras URL quedan igual. */
export const tmdbSize = (url, size) => (typeof url === 'string' ? url.replace(TMDB, `$1${size}`) : url);

/**
 * `srcSet`/`sizes` para las fichas de un catálogo (150–210 px de ancho). El ancho
 * declarado va algo por encima del real para que el navegador nunca elija una
 * copia con menos píxeles que la pantalla. Nunca pide más que el original.
 * `fixed` (página ligera) obliga a un solo tamaño.
 */
export function posterSources(url, fixed = '') {
  const width = typeof url === 'string' ? Number(TMDB.exec(url)?.[2]) : 0;
  if (!width) return { src: url };
  if (fixed) return { src: tmdbSize(url, fixed) };
  if (width <= 342) return { src: url };
  return {
    src: tmdbSize(url, 'w342'),
    srcSet: `${tmdbSize(url, 'w342')} 342w, ${tmdbSize(url, 'w500')} 500w`,
    sizes: '(max-width: 640px) 55vw, 240px'
  };
}
