/**
 * Worker de api.kinora.com.co. Las páginas son archivos fijos; aquí entran
 * /api/video y /api/buscar (TMDB) y /embed/*, que redirige al reproductor real
 * de kinora.com.co y traduce antes los IDs de IMDb a TMDB.
 */
import {
  Fallo, TIPOS, darForma, darFormaBusqueda, leerIdioma, leerPedido, leerSitio, sitioBloqueado
} from './titulo.js';

const VERSION = 'v1';
const GUARDADO = { video: 12 * 3600, buscar: 6 * 3600, fallo: 600 };
const NAVEGADOR = 3600;

const SITIO = 'https://kinora.com.co';
const EMBED = /^\/embed\/(pelicula|serie)\/(tt\d{7,9})(\/\d{1,3}(?:\/\d{1,4})?)?$/;

const json = (cuerpo, estado = 200, cabeceras = {}) => new Response(JSON.stringify(cuerpo), {
  status: estado,
  headers: {
    'Content-Type': 'application/json; charset=utf-8',
    'X-Content-Type-Options': 'nosniff',
    'X-Robots-Tag': 'noindex',
    'Cache-Control': 'no-store',
    ...cabeceras
  }
});

function redirigir(url, ruta) {
  const destino = new URL(SITIO);
  destino.pathname = ruta;
  destino.search = url.search;
  return new Response(null, {
    status: 302,
    headers: {
      Location: destino.href,
      'Cache-Control': 'no-store',
      'X-Robots-Tag': 'noindex'
    }
  });
}

/** El iframe público vive en Kinora; este Worker solo traduce el ID y redirige. */
async function embed(env, url) {
  const ruta = url.pathname;
  const partes = EMBED.exec(ruta);
  if (!partes) return redirigir(url, ruta);
  const [, tipo, imdbId, resto = ''] = partes;
  try {
    const hallado = await tmdb(env, `find/${imdbId}`, { external_source: 'imdb_id' });
    const base = TIPOS[tipo];
    const tmdbId = hallado[`${base}_results`]?.[0]?.id;
    if (!tmdbId) return redirigir(url, ruta);
    return redirigir(url, `/embed/${tipo}/${tmdbId}${resto}`);
  } catch {
    return redirigir(url, ruta);
  }
}

async function tmdb(env, ruta, params) {
  const clave = env.TMDB_API_KEY;
  if (!clave) throw new Fallo('sin_configurar', 503);
  const url = new URL(`${env.TMDB_BASE || 'https://api.themoviedb.org/3'}/${ruta}`);
  for (const [nombre, valor] of Object.entries(params)) url.searchParams.set(nombre, valor);
  const headers = { Accept: 'application/json' };
  if (clave.startsWith('eyJ')) headers.Authorization = `Bearer ${clave}`;
  else url.searchParams.set('api_key', clave);
  let respuesta;
  try {
    respuesta = await fetch(url, { headers, signal: AbortSignal.timeout(8000) });
  } catch {
    throw new Fallo('tmdb_no_responde', 502);
  }
  if (respuesta.status === 404) throw new Fallo('titulo_no_encontrado', 404);
  if (!respuesta.ok) throw new Fallo('tmdb_no_responde', 502);
  return respuesta.json();
}

async function video(env, pedido) {
  const base = TIPOS[pedido.tipo];
  let id = pedido.id;
  if (id.startsWith('tt')) {
    const hallado = await tmdb(env, `find/${id}`, { external_source: 'imdb_id' });
    id = hallado[`${base}_results`]?.[0]?.id;
    if (!id) throw new Fallo('titulo_no_encontrado', 404);
  }
  const datos = await tmdb(env, `${base}/${id}`, { language: pedido.idioma });
  if (datos.adult) throw new Fallo('titulo_no_encontrado', 404);
  return darForma(datos, pedido);
}

/** Copia compartida en Cloudflare: el mismo título solo se pide a TMDB una vez cada varias horas. */
async function conCopia(ctx, clave, vida, producir) {
  const cache = caches.default;
  const guardada = await cache.match(clave);
  if (guardada) {
    const cuerpo = await guardada.json();
    const estado = Number(guardada.headers.get('X-Estado')) || 200;
    return json(cuerpo, estado, { 'Cache-Control': `public, max-age=${estado === 200 ? NAVEGADOR : 60}`, 'X-Kinora-Copia': 'si' });
  }
  let cuerpo;
  let estado = 200;
  try {
    cuerpo = await producir();
  } catch (error) {
    // «No existe» también se guarda; una caída de TMDB, no.
    if (!(error instanceof Fallo) || error.estado !== 404) throw error;
    cuerpo = { error: error.codigo };
    estado = 404;
  }
  ctx.waitUntil(cache.put(clave, new Response(JSON.stringify(cuerpo), {
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': `public, max-age=${estado === 200 ? vida : GUARDADO.fallo}`,
      'X-Estado': String(estado)
    }
  })));
  return json(cuerpo, estado, { 'Cache-Control': `public, max-age=${estado === 200 ? NAVEGADOR : 60}`, 'X-Kinora-Copia': 'no' });
}

async function permitir(limite, clave) {
  if (!limite) return;
  const { success } = await limite.limit({ key: clave });
  if (!success) throw new Fallo('demasiadas_peticiones', 429);
}

async function atender(request, env, ctx) {
  const url = new URL(request.url);
  if (request.method !== 'GET') throw new Fallo('metodo_no_permitido', 405);
  // El iframe llega desde páginas de terceros (Sec-Fetch-Site: cross-site).
  if (url.pathname.startsWith('/embed/')) return embed(env, url);
  // Los datos son para el generador; no es una copia abierta de TMDB.
  const origen = request.headers.get('Sec-Fetch-Site');
  if (origen && origen !== 'same-origin') throw new Fallo('origen_no_permitido', 403);

  const sitio = leerSitio(url.searchParams.get('sitio'));
  if (sitioBloqueado(sitio, env.SITIOS_BLOQUEADOS)) throw new Fallo('sitio_bloqueado', 403);
  await permitir(env.LIMITE_IP, request.headers.get('CF-Connecting-IP') || 'sin-ip');
  if (sitio !== 'directo') await permitir(env.LIMITE_SITIO, sitio);

  if (url.pathname === '/api/video') {
    const pedido = leerPedido(url.searchParams);
    const clave = [pedido.tipo, pedido.id, pedido.temporada ?? '-', pedido.idioma].join('/');
    return conCopia(ctx, `${url.origin}/_copia/${VERSION}/video/${clave}`, GUARDADO.video, () => video(env, pedido));
  }
  if (url.pathname === '/api/buscar') {
    const q = (url.searchParams.get('q') || '').trim().replace(/\s+/g, ' ').toLowerCase();
    if (q.length < 2 || q.length > 80) throw new Fallo('parametros_invalidos', 400);
    const idioma = leerIdioma(url.searchParams.get('idioma'));
    return conCopia(ctx, `${url.origin}/_copia/${VERSION}/buscar/${idioma}/${encodeURIComponent(q)}`, GUARDADO.buscar, async () => ({
      resultados: darFormaBusqueda(await tmdb(env, 'search/multi', { query: q, language: idioma, include_adult: 'false', page: '1' }))
    }));
  }
  throw new Fallo('ruta_no_encontrada', 404);
}

export default {
  async fetch(request, env, ctx) {
    try {
      return await atender(request, env, ctx);
    } catch (error) {
      if (error instanceof Fallo) {
        return json({ error: error.codigo }, error.estado, error.estado === 429 ? { 'Retry-After': '60' } : {});
      }
      console.error('fallo inesperado', error?.name);
      return json({ error: 'error_interno' }, 500);
    }
  }
};
