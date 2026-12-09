# Kinora Stream Scraper

Herramienta para **descubrir proveedores nuevos** para Kinora. Mientras ves un video en
cualquier sitio, encuentra los enlaces m3u8/mp4 que usa el reproductor y prueba si un
servidor podría usarlos, que es lo que de verdad importa para añadir un proveedor.

Tiene dos partes:

| Archivo | Dónde corre | Qué hace |
|---|---|---|
| `kinora-stream-scraper.user.js` | Tu navegador (Tampermonkey o Violentmonkey) | Captura los enlaces y los prueba **sin tus cookies** |
| `probe_stream_urls.py` | El servidor (la VM) | Confirma desde **otra IP** que el enlace sigue funcionando |

## Qué necesita un enlace para servirle a Kinora

El proxy de Kinora (`streams/hls_local.py`) pide cada enlace con el UA de Chrome, **sin
cookies** y como mucho con un `Referer`. Por eso un enlace solo sirve si:

1. Responde sin las cookies del navegador.
2. Responde desde otra IP (muchos tokens van atados a la IP de quien abrió la página).
3. Su primer segmento es video real (TS o fMP4), no una imagen ni una página de error.
4. No tiene DRM (Widevine, FairPlay o PlayReady). AES-128 sí sirve.
5. No es una playlist señuelo (1 o 2 segmentos cortos tipo «video no disponible»).
6. No caduca en menos de 20 minutos (lo que dura la caché de enlaces), o se puede
   resolver de nuevo al reproducir.

## Instalación (navegador)

1. Instala [Tampermonkey](https://www.tampermonkey.net/) o
   [Violentmonkey](https://violentmonkey.github.io/).
2. Abre
   [este enlace](https://raw.githubusercontent.com/Kinoraaa/Kinora/main/tools/stream_scraper/kinora-stream-scraper.user.js)
   y el gestor ofrecerá instalarlo. Las actualizaciones llegan solas desde el repositorio.
3. Desde el menú del gestor puedes **pausarlo** cuando no lo uses: mientras está activo
   engancha `fetch` y `XMLHttpRequest` en todas las páginas.

## Uso

1. Abre el sitio y **dale play** al video (los enlaces aparecen cuando el reproductor
   los pide). Aparece una pastilla «Kinora scrape» abajo a la derecha.
2. Abre el panel y pulsa **Probar**. Por cada enlace intenta, en este orden:
   sin headers → con `Referer` → con `Referer` y `Origin` → con tus cookies. Lo primero que
   funcione es lo que necesitaría el servidor. Luego baja la variante de mayor calidad y
   revisa el primer segmento.
3. Lee el veredicto:

   | Veredicto | Significado |
   |---|---|
   | **apto** | Funciona sin cookies ni headers. |
   | **apto con Referer** | Funciona sin cookies enviando el `Referer` indicado. |
   | **verificar en VM** | Funciona aquí, pero tiene una IP en la URL o caduca pronto. |
   | **no apto** | Necesita tus cookies, tiene DRM, es un señuelo o el segmento no es video. |

4. Pulsa **Copiar para VM** y en el servidor:

   ```bash
   python3 tools/stream_scraper/probe_stream_urls.py -
   # pega, Enter y Ctrl+D
   ```

   Prueba los enlaces desde la IP del servidor y, para los aptos, imprime la línea para
   `_REFERER_BY_SUFFIX` en `streams/hls_local.py` y el host para `STREAM_HOST_ALLOW`.
   Los enlaces con token caducan: pruébalos recién copiados.

Otras vistas y botones:

- **Providers**: agrupa por el reproductor (iframe) donde apareció el enlace y muestra
  el mejor veredicto de cada uno.
- **Enlaces**: todo lo capturado, con «sale de:», que es la respuesta (API o página) que
  contenía la URL. Es el punto de partida para escribir el proveedor en Python.
- **Resumen**: copia un texto con cada provider, su veredicto y su CDN.
- **JSON**: descarga el informe completo (`kinora.stream-scrape.v2`).
  `probe_stream_urls.py` también lo acepta.

`probe_stream_urls.py` también prueba una URL suelta:

```bash
python3 tools/stream_scraper/probe_stream_urls.py "https://cdn…/master.m3u8" --referer https://player…/
```

## Límites

- Lo que pase en un reproductor con DRM o en un `<video>` con `blob:` (MSE) se ve por las
  playlists que pide, no por el `src`.
- El navegador no puede probar otra IP: un **apto** en el navegador todavía puede fallar
  en el servidor. Confírmalo siempre con `probe_stream_urls.py`.
- Que un enlace sea apto no es todo: el proveedor además tiene que encontrar el título
  correcto (ver «Cómo aportar un proveedor» en el README principal).

## Privacidad

- No envía nada a ningún servidor de Kinora ni de terceros. Todo queda en tu navegador
  hasta que copias o descargas el informe.
- Las pruebas piden los enlaces sin cookies (`anonymous`), salvo el último intento, que
  existe solo para detectar si el sitio exige tu sesión.
- Ignora anuncios y medición conocidos (VAST, IMA, doubleclick, popads…).

Licencia MIT (ver [`LICENSE`](../../LICENSE)).
