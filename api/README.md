# api.kinora.com.co

Página, documentación y generador del iframe de Kinora. El iframe ya no vive aquí: `/embed/*`
redirige a `https://kinora.com.co/embed/*`, donde la web sirve `embed.html` con el mismo
reproductor (`StreamPlayer`, `EmbedApp`) y su backend. El Worker usa Cloudflare y no toca la VM.

## Mapa
- `src/worker.js`: `/embed/*` (redirect a Kinora y traducción IMDb → TMDB), `/api/video` y `/api/buscar`,
  límites y copia en caché (12 h y 6 h).
- `src/titulo.js`: funciones puras que validan la petición y dan forma a los datos de TMDB.
- `wrangler.jsonc`: `run_worker_first` incluye `/api/*` y `/embed/*`.
- `public/`: archivos fijos (gratis, no gastan peticiones del Worker).
  - `index.html` + `recursos/generador.js` y `codigo.js`: página y generador del iframe
    (película, serie, temporada, episodio e idioma). Empieza con Matrix y, en series, con Breaking Bad (`INICIAL`).
  - `recursos/contador.js`: flechas propias de temporada y episodio.
  - `recursos/pagina.js`, `pie.css` y `desplegable.js`: barra de scroll, pie y desplegable copiados del diseño de Kinora.
    El pie está escrito en `index.html` y en `docs/index.html`: cambia los dos.
  - `recursos/idioma.js`, `textos.js` y `previo.js`: idioma de la página (español, inglés, francés, portugués y alemán).
    El HTML está en español y cada frase es su clave en `textos.js`; si cambias una, cambia la otra (una prueba lo revisa).
    `previo.js` elige el idioma antes de pintar: el guardado, el del navegador o español.
  - `recursos/donaciones.js` y sus QR: copia de `src/lib/donations.js`. Se rehace con `node api/dev/donaciones.mjs`.
  - `docs/index.html`: documentación pública. Si cambian rutas, parámetros o errores, actualízala.
- `dev/pruebas.mjs`: TMDB de ejemplo (:8790) y «otra página» que inserta el video (:8791).
- `dev/api.test.mjs`: pruebas (entran en `npm run check`).

## Reglas
- Los archivos de `recursos/` llevan `?v=N`: al cambiarlos, súbelo en los HTML y en todos los `import` a la vez.
- Los datos de `/api/*` no se ofrecen como API abierta: rechazan peticiones de otros orígenes.
- El iframe es el reproductor real de Kinora; el Worker solo redirige y no proxya video ni HLS.
- `/embed/*` acepta `Sec-Fetch-Site: cross-site` porque se inserta en páginas de terceros.
- Si falla TMDB al traducir un ID de IMDb, el redirect se hace igual para que Kinora resuelva el error.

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
Abrir `http://localhost:8787` y `http://localhost:8791/?caso=normal|sandbox|errores`. En local el redirect
de `/embed/*` apunta a `kinora.com.co`; para probar el reproductor usa el servidor de la web (`python server.py`)
en `/embed/...`.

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
