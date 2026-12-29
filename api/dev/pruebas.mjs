/**
 * Apoyo para probar en local, sin clave de TMDB ni publicar nada:
 *   :8790  imita a TMDB con unos pocos títulos de ejemplo
 *   :8791  «otra página web» que inserta el video en varias situaciones
 * Uso: launch.json → «api-pruebas» junto a «api-web» (wrangler dev en :8787).
 */
import { createServer } from 'node:http';

const BASE = 'http://localhost:8787';
const PELI = { id: 603, title: 'The Matrix', backdrop_path: '/fNG7i7RqMErkcqhohV2a6cV1Ehy.jpg' };
const CORTO = { id: 45745, title: 'Sintel', backdrop_path: null };
const SERIE = { id: 1399, name: 'Una serie de ejemplo', backdrop_path: PELI.backdrop_path, seasons: [{ season_number: 1 }] };

createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  const ruta = url.pathname.replace('/3/', '');
  const dar = (cuerpo, estado = 200) => { res.writeHead(estado, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(cuerpo)); };
  console.log('TMDB', ruta);
  if (ruta === 'movie/603') return dar(PELI);
  if (ruta === 'movie/45745') return dar(CORTO);
  if (ruta === 'tv/1399') return dar(SERIE);
  if (ruta.startsWith('find/')) return dar({ movie_results: ruta === 'find/tt0133093' ? [{ id: 603 }] : [], tv_results: [] });
  if (ruta === 'search/multi') return dar({ results: [
    { media_type: 'movie', id: 603, title: 'The Matrix', release_date: '1999-03-31', poster_path: null },
    { media_type: 'tv', id: 1399, name: SERIE.name, first_air_date: '2011-04-17' }, { media_type: 'person', id: 1, name: 'X' }
  ] });
  return dar({ success: false }, 404);
}).listen(8790, '127.0.0.1');

const marco = (titulo, ruta, extra = '') =>
  `<h2>${titulo}</h2><iframe src="${BASE}${ruta}" style="width:100%;max-width:560px;aspect-ratio:16/9;border:0;border-radius:16px" allowfullscreen ${extra}></iframe>`;
const CASOS = {
  normal: marco('Película', '/embed/pelicula/603') + marco('Con anuncio de muestra', '/embed/serie/1399/1?muestra=1') + marco('Sin imagen', '/embed/pelicula/45745'),
  sandbox: marco('Sandbox con permisos', '/embed/pelicula/603', 'sandbox="allow-scripts allow-same-origin allow-popups"')
    + marco('Sandbox solo scripts', '/embed/pelicula/603', 'sandbox="allow-scripts"') + marco('Sandbox total', '/embed/pelicula/603', 'sandbox'),
  errores: marco('No existe', '/embed/pelicula/999') + marco('Temporada que no existe', '/embed/serie/1399/9') + marco('Mal escrita', '/embed/pelicula/abc')
};
createServer((req, res) => {
  const caso = new URL(req.url, 'http://x').searchParams.get('caso') || 'normal';
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
  res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Otra página</title>
<body style="max-width:980px;margin:24px auto;padding:0 14px;font-family:Georgia,serif;background:#f4f1ea;color:#222"><h1>El blog de otra persona</h1>${CASOS[caso] || CASOS.normal}`);
}).listen(8791, '127.0.0.1');
console.log('TMDB de ejemplo en :8790 · otra página en http://localhost:8791/?caso=normal|sandbox|errores');
