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

const numero = (valor, tope) => {
  if (valor === null || valor === '') return null;
  if (!/^\d{1,5}$/.test(valor) || Number(valor) > tope) throw new Fallo('parametros_invalidos', 400);
  return Number(valor);
};

export function leerIdioma(valor) {
  return IDIOMAS.includes(valor) ? valor : 'es-MX';
}

export function leerPais(valor, deteccion) {
  const pais = String(valor || deteccion || 'CO').toUpperCase();
  return /^[A-Z]{2}$/.test(pais) ? pais : 'CO';
}

/** Sitio que inserta la ficha. Es orientativo: solo sirve para repartir el uso. */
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

export function leerFicha(params, deteccion) {
  const tipo = params.get('tipo');
  const id = params.get('id') || '';
  if (!Object.hasOwn(TIPOS, tipo) || !/^(?:[1-9]\d{0,8}|tt\d{7,9})$/.test(id)) {
    throw new Fallo('parametros_invalidos', 400);
  }
  const temporada = tipo === 'serie' ? numero(params.get('temporada'), 200) : null;
  const episodio = tipo === 'serie' ? numero(params.get('episodio'), 5000) : null;
  if (episodio !== null && temporada === null) throw new Fallo('parametros_invalidos', 400);
  return {
    tipo, id, temporada, episodio,
    idioma: leerIdioma(params.get('idioma')),
    pais: leerPais(params.get('pais'), deteccion)
  };
}

const MODOS = [['flatrate', 'suscripcion'], ['free', 'gratis'], ['ads', 'gratis'], ['rent', 'alquiler'], ['buy', 'compra']];

/** Plataformas legales del país (datos de JustWatch a través de TMDB), sin repetir. */
export function dondeVer(datos, pais) {
  const region = datos?.['watch/providers']?.results?.[pais];
  const vistos = new Map();
  for (const [clave, modo] of MODOS) {
    for (const servicio of region?.[clave] || []) {
      if (vistos.has(servicio.provider_id) || vistos.size >= 8) continue;
      vistos.set(servicio.provider_id, {
        nombre: texto(servicio.provider_name, 60), logo: imagen(servicio.logo_path, 'w92'), modo
      });
    }
  }
  const enlace = /^https:\/\/www\.themoviedb\.org\//.test(region?.link || '') ? region.link : null;
  return { pais, enlace, servicios: [...vistos.values()] };
}

export function darForma(datos, pedido) {
  const serie = pedido.tipo === 'serie';
  let temporada = null;
  let episodio = null;
  if (pedido.temporada !== null) {
    const cruda = datos[`season/${pedido.temporada}`];
    if (!cruda || !Array.isArray(cruda.episodes)) throw new Fallo('temporada_no_encontrada', 404);
    temporada = {
      numero: pedido.temporada, nombre: texto(cruda.name, 120), episodios: cruda.episodes.length,
      sinopsis: texto(cruda.overview, 900), poster: imagen(cruda.poster_path, 'w500'), anio: anio(cruda.air_date)
    };
    if (pedido.episodio !== null) {
      const hallado = cruda.episodes.find(fila => fila.episode_number === pedido.episodio);
      if (!hallado) throw new Fallo('episodio_no_encontrado', 404);
      episodio = {
        numero: pedido.episodio, nombre: texto(hallado.name, 160), sinopsis: texto(hallado.overview, 900),
        imagen: imagen(hallado.still_path, 'w780'), duracion: hallado.runtime || null, anio: anio(hallado.air_date)
      };
    }
  }
  const autores = serie
    ? (datos.created_by || []).map(persona => persona.name)
    : (datos.credits?.crew || []).filter(persona => persona.job === 'Director').map(persona => persona.name);
  return {
    tipo: pedido.tipo,
    id: datos.id,
    titulo: texto(serie ? datos.name : datos.title, 200),
    anio: anio(serie ? datos.first_air_date : datos.release_date),
    duracion: (serie ? datos.episode_run_time?.[0] : datos.runtime) || null,
    temporadas: serie ? datos.number_of_seasons || null : null,
    generos: (datos.genres || []).slice(0, 3).map(genero => texto(genero.name, 40)),
    nota: datos.vote_count >= 5 ? Math.round(datos.vote_average * 10) / 10 : null,
    sinopsis: texto(datos.overview, 900),
    poster: imagen(datos.poster_path, 'w500'),
    fondo: imagen(datos.backdrop_path, 'w1280'),
    autores: autores.slice(0, 2).map(nombre => texto(nombre, 80)),
    reparto: (datos.credits?.cast || []).slice(0, 8).map(persona => ({
      nombre: texto(persona.name, 80), personaje: texto(persona.character, 80), foto: imagen(persona.profile_path, 'w185')
    })),
    temporada,
    episodio,
    donde: dondeVer(datos, pedido.pais),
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
