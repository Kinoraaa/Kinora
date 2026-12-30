/** Funciones puras del generador: dirección del reproductor y código del iframe. */
export const idValido = id => /^(?:[1-9]\d{0,8}|tt\d{7,9})$/.test(id);

export function rutaVideo({ tipo, id, temporada, episodio, idioma }) {
  let ruta = `/embed/${tipo === 'serie' ? 'serie' : 'pelicula'}/${id}`;
  if (tipo === 'serie' && /^\d{1,3}$/.test(String(temporada ?? ''))) {
    ruta += `/${Number(temporada)}`;
    if (/^\d{1,4}$/.test(String(episodio ?? '')) && Number(episodio) > 0) ruta += `/${Number(episodio)}`;
  }
  return idioma && idioma !== 'es-MX' ? `${ruta}?idioma=${encodeURIComponent(idioma)}` : ruta;
}

export function codigoIframe(base, ruta) {
  return `<iframe
  src="${(base + ruta).replaceAll('&', '&amp;')}"
  title="Kinora"
  style="width:100%;aspect-ratio:16/9;border:0;border-radius:16px"
  loading="lazy"
  allow="autoplay; fullscreen; encrypted-media; picture-in-picture"
  allowfullscreen></iframe>`;
}
