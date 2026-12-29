/**
 * Apoyo para probar en local, sin clave de TMDB ni publicar nada:
 *   :8790  imita a TMDB con unos pocos títulos de ejemplo
 *   :8791  «otra página web» que inserta la ficha en varias situaciones
 * Uso: launch.json → «api-pruebas» junto a «api-web» (wrangler dev en :8787).
 */
import { createServer } from 'node:http';

const FICHA = 'http://localhost:8787';
const persona = (name, character) => ({ name, character, profile_path: null });
const servicios = {
  results: {
    CO: {
      link: 'https://www.themoviedb.org/movie/45745/watch?locale=CO',
      flatrate: [{ provider_id: 1, provider_name: 'Plataforma Uno', logo_path: null }],
      rent: [{ provider_id: 2, provider_name: 'Plataforma Dos', logo_path: null }, { provider_id: 1, provider_name: 'Plataforma Uno', logo_path: null }]
    }
  }
};
const PELI = {
  id: 603, title: 'The Matrix', release_date: '1999-03-31', runtime: 136, vote_average: 8.24, vote_count: 9000,
  genres: [{ name: 'Acción' }, { name: 'Ciencia ficción' }], overview: 'Texto de ejemplo para comprobar el diseño. '.repeat(7),
  poster_path: '/f89U3ADr1oiB1s9GkdPOEpXUk5H.jpg', backdrop_path: '/fNG7i7RqMErkcqhohV2a6cV1Ehy.jpg',
  credits: { cast: ['Ana Ejemplo', 'Luis Muestra', 'Sara Prueba', 'Iván Modelo', 'Marta Demo'].map((n, i) => persona(n, `Papel ${i + 1}`)), crew: [] },
  'watch/providers': servicios
};
const CORTO = { ...PELI, id: 45745, title: 'Sintel', release_date: '2010-09-27', runtime: 15, poster_path: null, backdrop_path: null };
const SERIE = {
  ...PELI, id: 1399, title: undefined, name: 'Una serie con un título bastante largo para probar', first_air_date: '2011-04-17',
  number_of_seasons: 8, episode_run_time: [], 'watch/providers': { results: {} }
};
const TEMPORADA = {
  name: 'Temporada 1', overview: 'Sinopsis de la temporada.', air_date: '2011-04-17', poster_path: null,
  episodes: [1, 2, 3].map(n => ({ episode_number: n, name: `Episodio de prueba ${n}`, overview: `Sinopsis del episodio ${n}.`, runtime: 58, air_date: '2011-04-24', still_path: null }))
};

createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  const ruta = url.pathname.replace('/3/', '');
  const dar = (cuerpo, estado = 200) => { res.writeHead(estado, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(cuerpo)); };
  console.log('TMDB', ruta);
  if (ruta === 'movie/603') return dar(PELI);
  if (ruta === 'movie/45745') return dar(CORTO);
  if (ruta === 'tv/1399') return dar({ ...SERIE, 'season/1': TEMPORADA });
  if (ruta.startsWith('find/')) return dar({ movie_results: ruta === 'find/tt0133093' ? [{ id: 603 }] : [], tv_results: [] });
  if (ruta === 'search/multi') return dar({ results: [
    { media_type: 'movie', id: 603, title: 'The Matrix', release_date: '1999-03-31', poster_path: PELI.poster_path },
    { media_type: 'tv', id: 1399, name: SERIE.name, first_air_date: '2011-04-17' }, { media_type: 'person', id: 1, name: 'X' }
  ] });
  return dar({ success: false }, 404);
}).listen(8790, '127.0.0.1');

const marco = (titulo, ruta, extra = '', alto = 600) =>
  `<h2>${titulo}</h2><iframe src="${FICHA}${ruta}" width="100%" height="${alto}" style="border:0;border-radius:16px" allowfullscreen ${extra}></iframe>`;
const CASOS = {
  normal: marco('Película', '/embed/pelicula/603') + marco('Episodio', '/embed/serie/1399/1/2'),
  sandbox: marco('Sandbox con permisos', '/embed/pelicula/603', 'sandbox="allow-scripts allow-same-origin allow-popups"', 360)
    + marco('Sandbox solo scripts', '/embed/pelicula/603', 'sandbox="allow-scripts"', 360) + marco('Sandbox total', '/embed/pelicula/603', 'sandbox', 360),
  errores: marco('No existe', '/embed/pelicula/999', '', 300) + marco('Episodio que no existe', '/embed/serie/1399/1/9', '', 300) + marco('Mal escrita', '/embed/pelicula/abc', '', 300)
};
createServer((req, res) => {
  const caso = new URL(req.url, 'http://x').searchParams.get('caso') || 'normal';
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
  res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Otra página</title>
<body style="max-width:980px;margin:24px auto;padding:0 14px;font-family:Georgia,serif;background:#f4f1ea;color:#222"><h1>El blog de otra persona</h1>${CASOS[caso] || CASOS.normal}`);
}).listen(8791, '127.0.0.1');
console.log('TMDB de ejemplo en :8790 · otra página en http://localhost:8791/?caso=normal|sandbox|errores');
