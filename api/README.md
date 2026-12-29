# api.kinora.com.co

Página, documentación e iframe de tráilers de Kinora. El iframe muestra solo el video. Vive entera en Cloudflare: **no usa la VM**
ni `server.py`, y no reproduce películas ni episodios.

## Mapa
- `src/worker.js`: rutas `/api/video` y `/api/buscar`, límites y copia en caché (12 h y 6 h).
- `src/titulo.js`: funciones puras que validan la petición y dan forma a los datos de TMDB.
- `public/`: archivos fijos (gratis, no gastan peticiones del Worker).
  - `index.html` + `recursos/generador.js` y `codigo.js`: página y generador del iframe.
  - `docs/index.html`: documentación pública. Si cambian rutas, límites o errores, actualízala.
  - `embed/video.*`: el marco. `#video` es el hueco del tráiler y `cargarAnuncio()` el del anuncio (tope de 10 s).
    `_redirects` lo sirve en `/embed/pelicula/*` y `/embed/serie/*`.
  - `embed/versiculos.js`: copia de `src/lib/verses.js` para la portada. Se rehace con `node api/dev/versiculos.mjs`.
  - `embed/guardia.js`: avisos de `sandbox` y de bloqueador. `embed/ads.html` es el señuelo.
- `dev/pruebas.mjs`: TMDB de ejemplo (:8790) y «otra página» que inserta el video (:8791). `?muestra=1` enseña el recorrido con anuncio, solo en local.
- Pruebas: `tests/apiVideo.test.mjs` (entran en `npm run check`).

## Reglas
- Es para tráilers oficiales y video con permiso. No conectarlo a `streams/`.
- `trailer` sale siempre `null` hasta que se active. Sin tráiler no se pide anuncio ni se busca un bloqueador.
- El anuncio propio va solo con archivos de video autorizados, no delante del reproductor de YouTube.
- Al conectar la red de anuncios hay que abrir su dominio en `_headers` (`media-src`, `connect-src`).
- Los datos no se ofrecen como API abierta: `/api/*` rechaza peticiones de otros orígenes.
- Un aviso de bloqueador exige dos comprobaciones seguidas. Red lenta o anuncio vacío no cuentan.

## Probar en local
```
node api/dev/pruebas.mjs
npx wrangler@4 dev --config api/wrangler.jsonc --port 8787 --var TMDB_BASE:http://127.0.0.1:8790/3 --var TMDB_API_KEY:muestra
```
Abrir `http://localhost:8787` y `http://localhost:8791/?caso=normal|sandbox|errores`. En local, Chrome
impide cargar los estilos dentro de un `sandbox` sin `allow-same-origin`; publicado no ocurre.

## Publicar
La cuenta de Cloudflare debe tener la zona `kinora.com.co`; el dominio se crea solo.
```
npx wrangler@4 deploy --config api/wrangler.jsonc
npx wrangler@4 secret put TMDB_API_KEY --config api/wrangler.jsonc
```
El plan gratuito da 100.000 peticiones diarias al Worker, compartidas con los demás Workers de la cuenta.
Para cortar el acceso a un sitio: variable `SITIOS_BLOQUEADOS`.
