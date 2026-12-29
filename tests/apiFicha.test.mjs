import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import worker from '../api/src/worker.js';
import { darForma, dondeVer, leerFicha, sitioBloqueado } from '../api/src/ficha.js';
import { altoValido, codigoIframe, idValido, rutaFicha } from '../api/public/recursos/codigo.js';

const q = texto => new URLSearchParams(texto);
const falla = (texto, codigo) => assert.throws(() => leerFicha(q(texto)), error => error.codigo === codigo);

const PELI = {
  id: 603, title: 'Matrix', release_date: '1999-03-31', runtime: 136, vote_average: 8.24, vote_count: 10, overview: 'Hola',
  poster_path: '/a.jpg', backdrop_path: '/../x.jpg', genres: [], credits: { cast: [], crew: [] }
};
const SERIE = {
  id: 1399, name: 'Serie', first_air_date: '2011-04-17', number_of_seasons: 8, overview: 'Hola',
  'season/1': { name: 'T1', episodes: [{ episode_number: 2, name: 'Dos', overview: '' }] }
};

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

test('acepta TMDB e IMDb y rechaza lo demás', () => {
  assert.equal(leerFicha(q('tipo=pelicula&id=603')).id, '603');
  assert.equal(leerFicha(q('tipo=serie&id=tt0944947&temporada=1&episodio=2')).episodio, 2);
  assert.equal(leerFicha(q('tipo=pelicula&id=603&pais=xx1'), 'MX').pais, 'CO');
  assert.equal(leerFicha(q('tipo=pelicula&id=603'), 'MX').pais, 'MX');
  for (const malo of ['tipo=pelicula&id=0', 'tipo=pelicula&id=../1', 'tipo=__proto__&id=1', 'tipo=serie&id=1&episodio=2', 'tipo=serie&id=1&temporada=-1']) {
    falla(malo, 'parametros_invalidos');
  }
});

test('la ficha sale limpia y con el hueco del tráiler vacío', () => {
  const ficha = darForma({ ...PELI, videos: { results: [{ key: 'abc' }] } }, leerFicha(q('tipo=pelicula&id=603')));
  assert.equal(ficha.trailer, null);
  assert.equal(ficha.fondo, null, 'una ruta de imagen rara no pasa');
  assert.equal(ficha.nota, 8.2);
  assert.ok(!JSON.stringify(ficha).includes('abc'));
});

test('episodios y temporadas que no existen dan su propio error', () => {
  const pedido = texto => darForma(SERIE, leerFicha(q(`tipo=serie&id=1399&${texto}`)));
  assert.equal(pedido('temporada=1&episodio=2').episodio.nombre, 'Dos');
  assert.throws(() => pedido('temporada=1&episodio=9'), error => error.codigo === 'episodio_no_encontrado');
  assert.throws(() => pedido('temporada=7'), error => error.codigo === 'temporada_no_encontrada');
});

test('dónde ver: por país, sin repetir y con la suscripción primero', () => {
  const datos = { 'watch/providers': { results: { CO: {
    link: 'https://malo.example/', flatrate: [{ provider_id: 1, provider_name: 'Uno' }], buy: [{ provider_id: 1, provider_name: 'Uno' }, { provider_id: 2, provider_name: 'Dos' }]
  } } } };
  const { servicios, enlace } = dondeVer(datos, 'CO');
  assert.deepEqual(servicios.map(s => [s.nombre, s.modo]), [['Uno', 'suscripcion'], ['Dos', 'compra']]);
  assert.equal(enlace, null);
  assert.deepEqual(dondeVer(datos, 'MX').servicios, []);
});

test('el Worker guarda copia: la segunda visita no llama a TMDB', async () => {
  const { respuesta, cuerpo, llamadas, una } = await pedir('/api/ficha?tipo=pelicula&id=603');
  assert.equal(respuesta.status, 200);
  assert.equal(cuerpo.titulo, 'Matrix');
  const antes = llamadas.length;
  const segunda = await una();
  assert.equal(segunda.headers.get('X-Kinora-Copia'), 'si');
  assert.equal(llamadas.length, antes);
});

test('IMDb se traduce a TMDB', async () => {
  const { cuerpo, llamadas } = await pedir('/api/ficha?tipo=pelicula&id=tt0133093', {
    tmdb: url => (url.pathname.includes('/find/') ? { movie_results: [{ id: 603 }] } : PELI)
  });
  assert.equal(cuerpo.id, 603);
  assert.match(llamadas[0].pathname, /find\/tt0133093$/);
});

test('errores: sin clave, no existe, adultos, otro origen y método', async () => {
  const ruta = '/api/ficha?tipo=pelicula&id=603';
  assert.equal((await pedir(ruta, { env: { TMDB_API_KEY: '' } })).cuerpo.error, 'sin_configurar');
  assert.equal((await pedir(ruta, { tmdb: () => null })).respuesta.status, 404);
  assert.equal((await pedir(ruta, { tmdb: () => ({ ...PELI, adult: true }) })).cuerpo.error, 'titulo_no_encontrado');
  assert.equal((await pedir(ruta, { headers: { 'Sec-Fetch-Site': 'cross-site' } })).respuesta.status, 403);
  assert.equal((await pedir(ruta, { method: 'POST' })).respuesta.status, 405);
});

test('límites por conexión y por sitio, y sitios bloqueados', async () => {
  const claves = [];
  const limite = success => ({ limit: async ({ key }) => { claves.push(key); return { success }; } });
  const ruta = '/api/ficha?tipo=pelicula&id=603&sitio=www.Blog.com';
  const cortado = await pedir(ruta, { env: { LIMITE_IP: limite(true), LIMITE_SITIO: limite(false) }, headers: { 'CF-Connecting-IP': '1.2.3.4' } });
  assert.equal(cortado.respuesta.status, 429);
  assert.equal(cortado.respuesta.headers.get('Retry-After'), '60');
  assert.deepEqual(claves, ['1.2.3.4', 'blog.com']);
  assert.equal(cortado.llamadas.length, 0);
  assert.equal((await pedir(ruta, { env: { SITIOS_BLOQUEADOS: 'otro.net, blog.com' } })).cuerpo.error, 'sitio_bloqueado');
  assert.ok(sitioBloqueado('a.blog.com', 'blog.com') && !sitioBloqueado('miblog.com', 'blog.com'));
});

test('el generador arma direcciones y código correctos', () => {
  assert.equal(rutaFicha({ tipo: 'pelicula', id: '603', temporada: '1', idioma: 'es-MX' }), '/embed/pelicula/603');
  assert.equal(rutaFicha({ tipo: 'serie', id: '1399', temporada: '1', episodio: '2', idioma: 'en-US', pais: 'CO' }), '/embed/serie/1399/1/2?idioma=en-US&pais=CO');
  assert.equal(rutaFicha({ tipo: 'serie', id: '1399', episodio: '2' }), '/embed/serie/1399');
  const codigo = codigoIframe('https://x', '/e?a=1&b=2', 99999);
  assert.ok(codigo.includes('a=1&amp;b=2') && codigo.includes('height:1200px') && !codigo.includes('sandbox'));
  assert.equal(altoValido(''), 600);
  assert.ok(idValido('tt0133093') && !idValido('"><script>'));
});

const guardia = (() => {
  const caja = {};
  vm.runInNewContext(readFileSync(new URL('../api/public/embed/guardia.js', import.meta.url), 'utf8'), caja);
  return caja.KinoraGuardia;
})();

test('bloqueador: solo cuando es seguro, nunca por red lenta o caída', async () => {
  const probar = (control, senuelo, oculto = false) => guardia.hayBloqueador({
    control: async () => control.shift?.() ?? control, senuelo: async () => senuelo.shift?.() ?? senuelo, oculto: () => oculto, esperar: async () => {}
  });
  assert.equal(await probar('ok', 'ok'), false);
  assert.equal(await probar('ok', 'cortado'), true);
  assert.equal(await probar('ok', 'ok', true), true);
  assert.equal(await probar('ok', 'lento'), false);
  assert.equal(await probar('cortado', 'cortado'), false, 'sin internet no es un bloqueador');
  assert.equal(await probar(['ok', 'ok'], ['cortado', 'ok']), false, 'un corte suelto no cuenta');
});

test('sandbox: se detecta dentro de un iframe y no en uno normal', () => {
  const ventana = (origin, document) => { const v = { origin, document, self: 1, top: 2 }; return v; };
  const prohibido = { get domain() { return 'x'; }, set domain(_) { throw Object.assign(new Error(), { name: 'SecurityError' }); } };
  assert.equal(guardia.enSandbox(ventana('https://x', { domain: 'x' })), false);
  assert.equal(guardia.enSandbox(ventana('null', { domain: '' })), true);
  assert.equal(guardia.enSandbox(ventana('https://x', prohibido)), true);
  assert.equal(guardia.enSandbox({ origin: 'null', self: 1, top: 1, document: prohibido }), false);
});
