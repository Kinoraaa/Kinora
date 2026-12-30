import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import worker from '../src/worker.js';
import { darForma, leerPedido, sitioBloqueado } from '../src/titulo.js';
import { codigoIframe, idValido, rutaVideo } from '../public/recursos/codigo.js';

const q = texto => new URLSearchParams(texto);
const falla = (texto, codigo) => assert.throws(() => leerPedido(q(texto)), error => error.codigo === codigo);

const PELI = { id: 603, title: 'Matrix', overview: 'Una sinopsis', backdrop_path: '/a.jpg', credits: { cast: [{ name: 'Alguien' }] } };
const SERIE = { id: 1399, name: 'Serie', backdrop_path: '/../x.jpg', seasons: [{ season_number: 0 }, { season_number: 1 }] };

/** Worker con caché y TMDB de mentira. */
async function pedir(ruta, { env = {}, headers = {}, tmdb = () => PELI, method } = {}) {
  const guardado = new Map();
  const llamadas = [];
  globalThis.caches = { default: {
    match: async clave => guardado.get(clave)?.clone(),
    put: async (clave, respuesta) => { guardado.set(clave, respuesta); }
  } };
  globalThis.fetch = async url => {
    llamadas.push(new URL(url));
    const cuerpo = tmdb(new URL(url));
    return cuerpo ? Response.json(cuerpo) : new Response('{}', { status: 404 });
  };
  const una = () => worker.fetch(
    new Request(`https://api.kinora.com.co${ruta}`, { headers, method }), { TMDB_API_KEY: 'k', ...env }, { waitUntil: tarea => tarea }
  );
  const respuesta = await una();
  const texto = await respuesta.text();
  let cuerpo = null;
  try { cuerpo = JSON.parse(texto); } catch { /* redirect u otro cuerpo vacío */ }
  return { respuesta, cuerpo, texto, llamadas, una };
}

test('acepta TMDB e IMDb, temporadas y nada más', () => {
  assert.equal(leerPedido(q('tipo=pelicula&id=603')).id, '603');
  assert.equal(leerPedido(q('tipo=serie&id=tt0944947&temporada=0')).temporada, 0);
  assert.equal(leerPedido(q('tipo=pelicula&id=603&idioma=xx')).idioma, 'es-MX');
  for (const malo of ['tipo=pelicula&id=0', 'tipo=pelicula&id=../1', 'tipo=__proto__&id=1', 'tipo=pelicula&id=1&temporada=1', 'tipo=serie&id=1&temporada=-1']) {
    falla(malo, 'parametros_invalidos');
  }
});

test('solo sale lo que el marco necesita, con el hueco del tráiler vacío', () => {
  const datos = darForma({ ...PELI, videos: { results: [{ key: 'abc' }] } }, leerPedido(q('tipo=pelicula&id=603')));
  assert.deepEqual(Object.keys(datos).sort(), ['id', 'imagen', 'temporada', 'tipo', 'titulo', 'trailer']);
  assert.equal(datos.trailer, null);
});

test('temporadas: la que no existe da su propio error y una imagen rara no pasa', () => {
  const pedido = n => darForma(SERIE, leerPedido(q(`tipo=serie&id=1399&temporada=${n}`)));
  assert.equal(pedido(1).imagen, null);
  assert.throws(() => pedido(7), error => error.codigo === 'temporada_no_encontrada');
});

test('el Worker guarda copia: la segunda visita no llama a TMDB', async () => {
  const { respuesta, cuerpo, llamadas, una } = await pedir('/api/video?tipo=pelicula&id=603');
  assert.equal(respuesta.status, 200);
  assert.equal(cuerpo.titulo, 'Matrix');
  const antes = llamadas.length;
  const segunda = await una();
  assert.equal(segunda.headers.get('X-Kinora-Copia'), 'si');
  assert.equal(llamadas.length, antes);
});

test('IMDb se traduce a TMDB', async () => {
  const { cuerpo, llamadas } = await pedir('/api/video?tipo=pelicula&id=tt0133093', {
    tmdb: url => (url.pathname.includes('/find/') ? { movie_results: [{ id: 603 }] } : PELI)
  });
  assert.equal(cuerpo.id, 603);
  assert.match(llamadas[0].pathname, /find\/tt0133093$/);
});

test('errores: sin clave, no existe, adultos, otro origen y método', async () => {
  const ruta = '/api/video?tipo=pelicula&id=603';
  assert.equal((await pedir(ruta, { env: { TMDB_API_KEY: '' } })).cuerpo.error, 'sin_configurar');
  assert.equal((await pedir(ruta, { tmdb: () => null })).respuesta.status, 404);
  assert.equal((await pedir(ruta, { tmdb: () => ({ ...PELI, adult: true }) })).cuerpo.error, 'titulo_no_encontrado');
  assert.equal((await pedir(ruta, { headers: { 'Sec-Fetch-Site': 'cross-site' } })).respuesta.status, 403);
  assert.equal((await pedir(ruta, { method: 'POST' })).respuesta.status, 405);
});

test('límites por conexión y por sitio, y sitios bloqueados', async () => {
  const claves = [];
  const limite = success => ({ limit: async ({ key }) => { claves.push(key); return { success }; } });
  const ruta = '/api/video?tipo=pelicula&id=603&sitio=www.Blog.com';
  const cortado = await pedir(ruta, { env: { LIMITE_IP: limite(true), LIMITE_SITIO: limite(false) }, headers: { 'CF-Connecting-IP': '1.2.3.4' } });
  assert.equal(cortado.respuesta.status, 429);
  assert.equal(cortado.respuesta.headers.get('Retry-After'), '60');
  assert.deepEqual(claves, ['1.2.3.4', 'blog.com']);
  assert.equal(cortado.llamadas.length, 0);
  assert.equal((await pedir(ruta, { env: { SITIOS_BLOQUEADOS: 'otro.net, blog.com' } })).cuerpo.error, 'sitio_bloqueado');
  assert.ok(sitioBloqueado('a.blog.com', 'blog.com') && !sitioBloqueado('miblog.com', 'blog.com'));
});

test('el embed redirige al reproductor de Kinora aunque venga de otra página', async () => {
  const { respuesta, llamadas } = await pedir('/embed/pelicula/603?idioma=en-US', { headers: { 'Sec-Fetch-Site': 'cross-site' } });
  assert.equal(respuesta.status, 302);
  assert.equal(respuesta.headers.get('Location'), 'https://kinora.com.co/embed/pelicula/603?idioma=en-US');
  assert.equal(llamadas.length, 0);
  const serie = await pedir('/embed/serie/1399/1/2');
  assert.equal(serie.respuesta.headers.get('Location'), 'https://kinora.com.co/embed/serie/1399/1/2');
  assert.equal((await pedir('/embed/pelicula/603', { method: 'POST' })).respuesta.status, 405);
});

test('el embed traduce IMDb a TMDB y, si falla, redirige igual', async () => {
  const { respuesta, llamadas } = await pedir('/embed/pelicula/tt0133093', {
    tmdb: url => (url.pathname.includes('/find/') ? { movie_results: [{ id: 603 }] } : PELI)
  });
  assert.equal(respuesta.status, 302);
  assert.equal(respuesta.headers.get('Location'), 'https://kinora.com.co/embed/pelicula/603');
  assert.match(llamadas[0].pathname, /find\/tt0133093$/);

  const serie = await pedir('/embed/serie/tt0944947/1?idioma=fr-FR', {
    tmdb: () => ({ tv_results: [{ id: 1399 }] })
  });
  assert.equal(serie.respuesta.headers.get('Location'), 'https://kinora.com.co/embed/serie/1399/1?idioma=fr-FR');

  const caido = await pedir('/embed/pelicula/tt0133093', {
    tmdb: url => (url.pathname.includes('/find/') ? null : PELI)
  });
  assert.equal(caido.respuesta.status, 302);
  assert.equal(caido.respuesta.headers.get('Location'), 'https://kinora.com.co/embed/pelicula/tt0133093');
});

test('el generador arma direcciones y código correctos', () => {
  assert.equal(rutaVideo({ tipo: 'pelicula', id: '603', temporada: '1', episodio: '2', idioma: 'es-MX' }), '/embed/pelicula/603');
  assert.equal(rutaVideo({ tipo: 'serie', id: '1399', temporada: '1', episodio: '2', idioma: 'en-US' }), '/embed/serie/1399/1/2?idioma=en-US');
  assert.equal(rutaVideo({ tipo: 'serie', id: '1399', temporada: '', episodio: '2', idioma: 'es-MX' }), '/embed/serie/1399');
  const codigo = codigoIframe('https://x', '/e?a=1&b=2');
  assert.ok(codigo.includes('a=1&amp;b=2') && codigo.includes('aspect-ratio:16/9') && codigo.includes('title="Kinora"') && !codigo.includes('sandbox'));
  assert.ok(idValido('tt0133093') && !idValido('"><script>'));
});

test('las donaciones son las mismas de Kinora, con sus QR', async () => {
  const { DONATION_COINS } = await import('../../src/lib/donations.js');
  const { MONEDAS } = await import('../public/recursos/donaciones.js');
  assert.deepEqual(MONEDAS, DONATION_COINS.map(({ id, symbol, network, address }) => ({ id, symbol, network, address })), 'Ejecuta: node api/dev/donaciones.mjs');
  for (const { id, qr } of DONATION_COINS) {
    const leer = ruta => readFileSync(new URL(`../../${ruta}`, import.meta.url));
    assert.ok(leer(`public${qr}`).equals(leer(`api/public/recursos/donaciones/${id}.png`)), `QR distinto: ${id}`);
  }
});

test('el pie es el mismo en la página y en la documentación', () => {
  const pie = ruta => readFileSync(new URL(`../public/${ruta}`, import.meta.url), 'utf8').match(/<footer[\s\S]*<\/footer>/)[0];
  assert.equal(pie('index.html'), pie('docs/index.html'));
});
