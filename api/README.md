# api.kinora.com.co

Página, documentación y ficha en iframe de Kinora. Vive entera en Cloudflare: **no usa la VM**
ni `server.py`, y no maneja video.

## Mapa
- `src/worker.js`: rutas `/api/ficha` y `/api/buscar`, límites y copia en caché (12 h y 6 h).
- `src/ficha.js`: funciones puras que validan la petición y dan forma a los datos de TMDB.
- `public/`: archivos fijos (gratis, no gastan peticiones del Worker).
  - `index.html` + `recursos/generador.js` y `codigo.js`: página y generador del iframe.
  - `docs/index.html`: documentación pública. Si cambian rutas, límites o errores, actualízala.
  - `embed/ficha.*`: la ficha. `_redirects` la sirve en `/embed/pelicula/*` y `/embed/serie/*`.
  - `embed/guardia.js`: avisos de `sandbox` y de bloqueador. `embed/ads.html` es el señuelo.
  - `espacio.*`: un anuncio en su propio documento. Las claves son las de `src/lib/ads.js`.
- `dev/pruebas.mjs`: TMDB de ejemplo (:8790) y «otra página» que inserta la ficha (:8791).
- Pruebas: `tests/apiFicha.test.mjs` (entran en `npm run check`).

## Reglas
- La ficha es informativa: datos de TMDB y plataformas legales. No conectarla a `streams/`.
- `trailer` sale siempre `null`. Cuando se active, solo tráileres oficiales. Si son de YouTube,
  revisar antes sus condiciones: no se puede tapar su reproductor ni exigir ver anuncios.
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
