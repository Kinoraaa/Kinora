/** Funciones puras del generador: dirección de la ficha y código del iframe. */
export const idValido = id => /^(?:[1-9]\d{0,8}|tt\d{7,9})$/.test(id);

const entero = valor => (/^\d{1,4}$/.test(String(valor ?? '')) ? String(Number(valor)) : '');

export function rutaFicha({ tipo, id, temporada, episodio, idioma, pais }) {
  let ruta = `/embed/${tipo === 'serie' ? 'serie' : 'pelicula'}/${id}`;
  if (tipo === 'serie' && entero(temporada)) {
    ruta += `/${entero(temporada)}`;
    if (entero(episodio)) ruta += `/${entero(episodio)}`;
  }
  const params = new URLSearchParams();
  if (idioma && idioma !== 'es-MX') params.set('idioma', idioma);
  if (pais) params.set('pais', pais);
  const cola = params.toString();
  return cola ? `${ruta}?${cola}` : ruta;
}

export function altoValido(valor) {
  const alto = Math.round(Number(valor)) || 600;
  return Math.min(1200, Math.max(360, alto));
}

export function codigoIframe(base, ruta, alto) {
  return `<iframe
  src="${(base + ruta).replaceAll('&', '&amp;')}"
  title="Ficha de Kinora"
  style="width:100%;height:${altoValido(alto)}px;border:0;border-radius:16px"
  loading="lazy"
  allow="fullscreen; encrypted-media; picture-in-picture"
  allowfullscreen></iframe>`;
}
