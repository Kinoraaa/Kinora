# api.kinora.com.co

Página, documentación e iframe de tráilers de Kinora. El iframe muestra solo el video. Vive entera en Cloudflare: **no usa la VM**
ni `server.py`, y no reproduce películas ni episodios.

## Mapa
- `src/worker.js`: rutas `/api/video` y `/api/buscar`, límites y copia en caché (12 h y 6 h).
- `src/titulo.js`: funciones puras que validan la petición y dan forma a los datos de TMDB.
- `public/`: archivos fijos (gratis, no gastan peticiones del Worker).
  - `index.html` + `recursos/generador.js` y `codigo.js`: página y generador del iframe.
  - `recursos/pagina.js`, `pie.css` y `desplegable.js`: barra de scroll, pie y desplegable copiados del diseño de Kinora.
    El pie está escrito en `index.html` y en `docs/index.html`: cambia los dos.
  - `recursos/donaciones.js` y sus QR: copia de `src/lib/donations.js`. Se rehace con `node api/dev/donaciones.mjs`.
  - `docs/index.html`: documentación pública. Si cambian rutas, límites o errores, actualízala.
  - `embed/video.*`: el marco. `#video` es el hueco del tráiler.
    `_redirects` lo sirve en `/embed/pelicula/*` y `/embed/serie/*`.
  - `embed/versiculos.js`: copia de `src/lib/verses.js` para la portada. Se rehace con `node api/dev/versiculos.mjs`.
  - `embed/guardia.js`: detecta el `sandbox` para explicarlo.
- `dev/pruebas.mjs`: TMDB de ejemplo (:8790) y «otra página» que inserta el video (:8791).
- `dev/api.test.mjs`: pruebas (entran en `npm run check`).

## Reglas
- Es para tráilers oficiales y video con permiso. No conectarlo a `streams/`.
- `trailer` sale siempre `null` hasta que se active.
- Los datos no se ofrecen como API abierta: `/api/*` rechaza peticiones de otros orígenes.

## La VM no guarda esta carpeta
Se excluye una sola vez, dentro del clon de la VM. No toca lo demás ni reinicia nada, y vale para los siguientes `git pull`:
```
git config core.sparseCheckout true && git config core.sparseCheckoutCone false && printf '/*\n!/api/\n' > .git/info/sparse-checkout && git sparse-checkout reapply
```
Por eso nada fuera de `api/` puede depender de ella.

## Probar en local
```
node api/dev/pruebas.mjs
npx wrangler@4 dev --config api/wrangler.jsonc --port 8787 --var TMDB_BASE:http://127.0.0.1:8790/3 --var TMDB_API_KEY:muestra
```
Abrir `http://localhost:8787` y `http://localhost:8791/?caso=normal|sandbox|errores`. En local, Chrome
impide cargar los estilos dentro de un `sandbox` sin `allow-same-origin`; publicado no ocurre.

## Publicar
La cuenta de Cloudflare debe tener la zona `kinora.com.co`; el dominio se crea solo. El usuario que publica necesita
permiso sobre Workers y sobre esa zona: con «Individual Workers Admin» no basta.
```
npx wrangler@4 deploy --config api/wrangler.jsonc
npx wrangler@4 secret put TMDB_API_KEY --config api/wrangler.jsonc
```
Publicado por primera vez el 2026-12-30 con la API de Cloudflare, porque la sesión de wrangler del PC no incluía la
cuenta de Kinora. Si se vuelve a subir así, usar `keep_bindings: ["secret_text"]`: sin eso se borra `TMDB_API_KEY`.
El plan gratuito da 100.000 peticiones diarias al Worker, compartidas con los demás Workers de la cuenta.
Para cortar el acceso a un sitio: variable `SITIOS_BLOQUEADOS`.
