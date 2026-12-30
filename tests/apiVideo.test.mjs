import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import worker from '../api/src/worker.js';
import { darForma, leerPedido, sitioBloqueado } from '../api/src/titulo.js';
import { codigoIframe, idValido, rutaVideo } from '../api/public/recursos/codigo.js';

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
  return { respuesta, cuerpo: await respuesta.json(), llamadas, una };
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

test('el generador arma direcciones y código correctos', () => {
  assert.equal(rutaVideo({ tipo: 'pelicula', id: '603', temporada: '1', idioma: 'es-MX' }), '/embed/pelicula/603');
  assert.equal(rutaVideo({ tipo: 'serie', id: '1399', temporada: '1', idioma: 'en-US' }), '/embed/serie/1399/1?idioma=en-US');
  const codigo = codigoIframe('https://x', '/e?a=1&b=2');
  assert.ok(codigo.includes('a=1&amp;b=2') && codigo.includes('aspect-ratio:16/9') && !codigo.includes('sandbox'));
  assert.ok(idValido('tt0133093') && !idValido('"><script>'));
});

test('los versículos del iframe son los mismos de Kinora', async () => {
  const { BIBLE_VERSES } = await import('../src/lib/verses.js');
  const contexto = { self: {} };
  vm.runInNewContext(readFileSync(new URL('../api/public/embed/versiculos.js', import.meta.url), 'utf8'), contexto);
  assert.deepEqual(JSON.parse(JSON.stringify(contexto.self.KinoraVersiculos)), BIBLE_VERSES, 'Ejecuta: node api/dev/versiculos.mjs');
});

const guardia = (() => {
  const caja = {};
  vm.runInNewContext(readFileSync(new URL('../api/public/embed/guardia.js', import.meta.url), 'utf8'), caja);
  return caja.KinoraGuardia;
})();

test('sandbox: se detecta dentro de un iframe y no en uno normal', () => {
  const ventana = (origin, document) => { const v = { origin, document, self: 1, top: 2 }; return v; };
  const prohibido = { get domain() { return 'x'; }, set domain(_) { throw Object.assign(new Error(), { name: 'SecurityError' }); } };
  assert.equal(guardia.enSandbox(ventana('https://x', { domain: 'x' })), false);
  assert.equal(guardia.enSandbox(ventana('null', { domain: '' })), true);
  assert.equal(guardia.enSandbox(ventana('https://x', prohibido)), true);
  assert.equal(guardia.enSandbox({ origin: 'null', self: 1, top: 1, document: prohibido }), false);
});

test('las donaciones son las mismas de Kinora, con sus QR', async () => {
  const { DONATION_COINS } = await import('../src/lib/donations.js');
  const { MONEDAS } = await import('../api/public/recursos/donaciones.js');
  assert.deepEqual(MONEDAS, DONATION_COINS.map(({ id, symbol, network, address }) => ({ id, symbol, network, address })), 'Ejecuta: node api/dev/donaciones.mjs');
  for (const { id, qr } of DONATION_COINS) {
    const leer = ruta => readFileSync(new URL(`../${ruta}`, import.meta.url));
    assert.ok(leer(`public${qr}`).equals(leer(`api/public/recursos/donaciones/${id}.png`)), `QR distinto: ${id}`);
  }
});

test('el pie es el mismo en la página y en la documentación', () => {
  const pie = ruta => readFileSync(new URL(`../api/public/${ruta}`, import.meta.url), 'utf8').match(/<footer[\s\S]*<\/footer>/)[0];
  assert.equal(pie('index.html'), pie('docs/index.html'));
});
