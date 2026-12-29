/** Funciones puras: validan lo que llega y dan forma a los datos de TMDB. */

export const IDIOMAS = Object.freeze(['es-MX', 'es-ES', 'en-US', 'pt-BR', 'fr-FR', 'de-DE']);
export const TIPOS = Object.freeze({ pelicula: 'movie', serie: 'tv' });

const IMG = 'https://image.tmdb.org/t/p/';
const imagen = (ruta, ancho) => (/^\/[\w-]+\.(?:jpg|png|webp)$/i.test(ruta || '') ? `${IMG}${ancho}${ruta}` : null);
const texto = (valor, tope) => String(valor || '').trim().slice(0, tope);
const anio = fecha => (/^\d{4}/.test(fecha || '') ? Number(fecha.slice(0, 4)) : null);

/** Error con código estable: el iframe y la documentación usan los mismos nombres. */
export class Fallo extends Error {
  constructor(codigo, estado) {
    super(codigo);
    this.codigo = codigo;
    this.estado = estado;
  }
}

export function leerIdioma(valor) {
  return IDIOMAS.includes(valor) ? valor : 'es-MX';
}

/** Sitio que inserta el video. Es orientativo: solo sirve para repartir el uso. */
export function leerSitio(valor) {
  const sitio = String(valor || '').toLowerCase().replace(/^www\./, '');
  return /^[a-z0-9.-]{1,120}$/.test(sitio) ? sitio : 'directo';
}

export function sitioBloqueado(sitio, lista) {
  return String(lista || '')
    .split(',')
    .map(entrada => entrada.trim().toLowerCase())
    .filter(Boolean)
    .some(entrada => sitio === entrada || sitio.endsWith(`.${entrada}`));
}

export function leerPedido(params) {
  const tipo = params.get('tipo');
  const id = params.get('id') || '';
  const temporada = params.get('temporada');
  if (!Object.hasOwn(TIPOS, tipo) || !/^(?:[1-9]\d{0,8}|tt\d{7,9})$/.test(id)) throw new Fallo('parametros_invalidos', 400);
  if (temporada !== null && (tipo !== 'serie' || !/^\d{1,3}$/.test(temporada))) throw new Fallo('parametros_invalidos', 400);
  return { tipo, id, temporada: temporada === null ? null : Number(temporada), idioma: leerIdioma(params.get('idioma')) };
}

/** Lo justo para el marco: nombre (solo para lectores de pantalla), imagen y tráiler. */
export function darForma(datos, pedido) {
  if (pedido.temporada !== null && !(datos.seasons || []).some(fila => fila.season_number === pedido.temporada)) {
    throw new Fallo('temporada_no_encontrada', 404);
  }
  return {
    tipo: pedido.tipo,
    id: datos.id,
    titulo: texto(pedido.tipo === 'serie' ? datos.name : datos.title, 200),
    temporada: pedido.temporada,
    imagen: imagen(datos.backdrop_path, 'w1280'),
    // Hueco reservado: aquí irá el tráiler oficial cuando se active.
    trailer: null
  };
}

export function darFormaBusqueda(datos) {
  return (datos.results || [])
    .filter(fila => (fila.media_type === 'movie' || fila.media_type === 'tv') && !fila.adult)
    .slice(0, 6)
    .map(fila => ({
      tipo: fila.media_type === 'movie' ? 'pelicula' : 'serie',
      id: fila.id,
      titulo: texto(fila.title || fila.name, 160),
      anio: anio(fila.release_date || fila.first_air_date),
      poster: imagen(fila.poster_path, 'w92')
    }));
}
