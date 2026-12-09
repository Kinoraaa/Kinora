<p align="center">
  <img src="public/assets/kinora-logo.png" alt="Kinora" width="120" />
</p>

<h1 align="center">Kinora</h1>

<p align="center">
  Películas, series, anime y TV en vivo, gratis y en un solo lugar.<br />
  <a href="https://kinora.com.co"><strong>Pruébalo en kinora.com.co</strong></a>
</p>

---

Kinora es un buscador y reproductor que reúne en una sola interfaz el catálogo de
[TMDB](https://www.themoviedb.org/) y decenas de fuentes de video públicas. Eliges un
título y el idioma del audio; Kinora busca en sus proveedores, valida que el stream sea
del título correcto y lo reproduce en su propio reproductor, sin ventanas emergentes.

Este repositorio contiene el código completo del sitio. **Los proveedores de streams son
software libre (MIT)**: puedes usarlos en tus proyectos y, sobre todo, ayudarnos a
mejorarlos. El nombre, el logo y el diseño de Kinora **no** son libres (ver
[Licencia](#licencia)).

## Índice

- [Funciones](#funciones)
- [Cómo funciona](#cómo-funciona)
- [Tecnologías](#tecnologías)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Ejecutarlo en local](#ejecutarlo-en-local)
- [Proveedores de streams](#proveedores-de-streams)
- [Cómo aportar un proveedor](#cómo-aportar-un-proveedor)
- [Reglas para contribuir](#reglas-para-contribuir)
- [Licencia](#licencia)
- [Aviso legal](#aviso-legal)
- [Contacto y seguridad](#contacto-y-seguridad)

## Funciones

- **Catálogo**: búsqueda, portada con tendencias, sagas, categorías, fichas con sinopsis,
  temporadas, reparto y títulos relacionados (datos de TMDB).
- **Reproducción multi-idioma**: español latino, castellano, inglés, francés, alemán,
  portugués y subtitulado. Cada idioma tiene su propia cadena de proveedores y nunca se
  mezclan audios.
- **Reproductor propio** basado en `hls.js`, con proxy HLS, subtítulos, cambio de fuente y
  reanudación.
- **TV en vivo**: más de mil canales públicos organizados por país y categoría.
- **Cuentas** con Google o Discord: perfil, historial, listas, logros y notificaciones.
- **Social**: comentarios por título, salas privadas para ver con amigos (cifradas de
  extremo a extremo), chat de voz por WebRTC y eventos públicos con varias pantallas.
- **Amigos y chat**: solicitudes de amistad por @usuario o desde el perfil, mensajes
  privados y un chat global automoderado, con respuestas, reacciones, emojis y GIFs. El
  panel se puede minimizar en una barra que se arrastra, avisa con sonido y funciona en
  tiempo real (long-polling). Los mensajes se guardan cifrados con AES-GCM y los GIFs pasan
  por el servidor, así GIPHY no ve la IP de nadie.
- **Control parental**, modo TV para pantallas grandes, 15 idiomas de interfaz y
  aplicación de escritorio.

## Cómo funciona

```
Navegador (React)  ──/api──▶  server.py  ──▶  TMDB (catálogo y metadatos)
       │                          │
       │                          └──▶  streams/service.py  ──▶  cadena de proveedores
       │                                       │                  (streams/providers/*)
       └──◀── HLS por el proxy de Kinora ◀─────┘
```

1. El frontend pide el catálogo a `server.py`, que consulta TMDB y guarda la respuesta en
   caché.
2. Al reproducir, `streams/service.py` toma la cadena de proveedores del idioma elegido
   (`streams/registry.py`) y los consulta en paralelo, ordenados por su historial de
   éxito.
3. Cada proveedor devuelve un resultado con el mismo formato (`streams/base.py`). El primero
   válido gana; los demás quedan como respaldo.
4. El video pasa por el proxy HLS de Kinora, así la fuente no ve la IP del usuario y el
   reproductor no depende de los reproductores (y anuncios) de terceros.

## Tecnologías

| Parte | Tecnología |
|---|---|
| Frontend | React 19, Vite 6, hls.js, GSAP, Motion |
| Backend | Python 3.10+ sin frameworks (`ThreadingHTTPServer`), `requests`, `curl_cffi`, `cryptography`, Pillow |
| Datos | SQLite (cuentas, comentarios, perfiles) y JSON (alias de títulos, canales) |
| Producción | VM Ubuntu + nginx detrás de Cloudflare |

## Estructura del proyecto

```
server.py              Servidor HTTP: API, proxy de TMDB, SEO, portadas OG y rutas
streams/               Motor de streams (licencia MIT)
  registry.py          Cadenas de proveedores por idioma y registro de proveedores
  service.py           Orquestador: consulta proveedores, caché de enlaces y respaldo
  base.py              Contrato común de los proveedores
  title_match.py       Validación de títulos contra todas las variantes de TMDB
  providers/           Un archivo por sitio fuente (más de 60)
  providers/*_core/    Resolvers grandes que usan algunos adaptadores
  social.py            Amigos, mensajes privados y chat global (cifrado y automoderación)
src/                   Frontend React (componentes, i18n, librerías)
web/                   Portadas Open Graph con Pillow
data/                  Alias de títulos y listas de canales de TV
scripts/               Herramientas: pruebas de proveedores y verificaciones
tools/stream_scraper/  Scraper para descubrir proveedores nuevos (licencia MIT)
tests/                 Tests de Python
worker/                Cloudflare Worker opcional para el proxy HLS
deploy/                Configuración de nginx y notas de rendimiento
```

## Ejecutarlo en local

Requisitos: **Python 3.10 o superior**, **Node.js 20 o superior** y una
[API key de TMDB](https://www.themoviedb.org/settings/api) (gratis).

```bash
git clone <url-del-repositorio>
cd kinora

python -m pip install -r requirements.txt
npm install

cp .env.example .env      # y escribe tu TMDB_API_KEY
```

Arranca el backend y el frontend en dos terminales:

```bash
python server.py          # API en http://localhost:8000
npm run dev               # interfaz en http://localhost:5173 (proxy /api → :8000)
```

Verificaciones:

```bash
npm run check             # sintaxis de Python + tests (segundos)
npm run check:full        # lo anterior + build del frontend
```

Las variables opcionales (inicio de sesión con Google o Discord, Turnstile, límites,
proxy) están documentadas en `.env.example`. Nunca subas tu `.env` al repositorio.

Para probar el chat de amigos sin cuentas reales hay una demo con datos de prueba, su
propia base de datos y claves aleatorias:

```bash
npm run build
python scripts/social_demo.py   # http://localhost:8020/_demo/login?as=admin (o ana, luis, sofi)
```

## Proveedores de streams

Un proveedor es una clase que, dado un ID de TMDB (o de IMDb), busca el título en un sitio
y devuelve la URL del stream. Todos viven en `streams/providers/` y siguen el contrato de
`streams/base.py`:

```python
{
    "stream_url": "https://…/master.m3u8",  # o None si no hubo resultado
    "stream_type": "hls",                    # "hls" | "mp4"
    "candidates": ["…"],                     # otras URLs válidas, en orden
    "ref_url": "https://sitio-fuente/…",     # Referer que exige la fuente
    "error": None,                           # o un código corto: "no_sources", "needs_imdb"…
    "provider": "mi_provider",
}
```

Las cadenas por idioma están en `CHAINS` (`streams/registry.py`). Para probar los
proveedores uno por uno, sin tocar métricas:

```bash
python scripts/probe_providers.py 550 --chain es-MX                 # película
python scripts/probe_providers.py 1399 --tv 1 1 --only vidsrc,hexa  # episodio
```

### Descubrir proveedores nuevos

[`tools/stream_scraper/`](tools/stream_scraper/) tiene un userscript para Tampermonkey o
Violentmonkey que, mientras ves un video en cualquier sitio, encuentra los m3u8/mp4 y
prueba si servirían a Kinora (sin cookies, con qué Referer, segmento real, sin DRM ni
señuelos). Lo que marque como apto se confirma desde el servidor con
`tools/stream_scraper/probe_stream_urls.py`. Instrucciones en su
[README](tools/stream_scraper/README.md).

## Cómo aportar un proveedor

¿Conoces un sitio que funciona y no está en Kinora, o arreglaste uno que dejó de
funcionar? Así se aporta:

1. **Crea el archivo** `streams/providers/mi_provider.py`:

   ```python
   from streams.base import BaseProvider, empty_result, ok_result
   from streams.title_match import pick_search_result, titles_for

   class MiProvider(BaseProvider):
       name = "mi_provider"
       langs = ("es",)            # idiomas de audio que entrega

       def resolve_movie(self, content_id):
           # 1. Busca con TODAS las variantes del título: titles_for(content_id, False)
           # 2. Valida el resultado con pick_search_result (título y año)
           # 3. Extrae el stream y devuélvelo con ok_result(...)
           return empty_result(self.name, error="no_sources")

       def resolve_tv(self, content_id, season=1, episode=1):
           return empty_result(self.name, error="no_sources")
   ```

2. **Regístralo** en el mapa de `_load_builtin()` y añádelo a la cadena del idioma
   correcto en `streams/registry.py`.
3. **Pruébalo** con `scripts/probe_providers.py --only mi_provider` en al menos una
   película y un episodio.
4. **Añade un test** en `tests/` que no dependa de la red (usa respuestas grabadas o
   *mocks*) y verifica que `npm run check` pase.
5. **Abre un Pull Request** explicando qué sitio usa, qué idiomas entrega y con qué
   títulos lo probaste.

### Reglas que todo proveedor debe cumplir

- **Matching estricto**: nunca busques con un solo título. Usa `titles_for()` y valida con
  `pick_search_result()` contra todas las variantes (año ±1). Es mejor no devolver nada
  que reproducir el título equivocado. Si un título no aparece, añade un alias en
  `data/title_aliases.json` en vez de relajar el filtro.
- **No mezcles idiomas**: declara en `langs` solo el audio que el sitio entrega de verdad.
- **Sin anuncios ni rastreadores**: devuelve el stream directo (HLS o MP4), no el
  reproductor del sitio.
- **Rápido y con límites**: respeta los tiempos de espera del cliente HTTP compartido
  (`streams/http_client.py`) y no hagas más peticiones de las necesarias.
- **Compatible con Python 3.10**: producción corre en 3.10, no uses sintaxis más nueva.
- **Sin secretos**: no escribas claves, tokens ni cookies personales en el código.

## Reglas para contribuir

- Abre un *issue* antes de cambios grandes para acordar el enfoque.
- Un Pull Request por cambio, con una descripción clara y tests.
- Los comentarios del código y los textos de la interfaz van en español.
- Las contribuciones a `streams/` se publican bajo la licencia MIT. Al enviarlas aceptas
  esa licencia.
- Las contribuciones al resto del proyecto (interfaz, diseño) se aceptan para mejorar
  kinora.com.co, pero no cambian lo que dice la sección [Licencia](#licencia).

## Licencia

Kinora usa una licencia dividida. El detalle está en [`LICENSE`](LICENSE):

| Parte | ¿Puedo usarla? |
|---|---|
| `streams/` (proveedores, motor de resolución, matching de títulos) | **Sí**, bajo licencia **MIT**. |
| `tools/stream_scraper/` (scraper de streams y verificador) | **Sí**, bajo licencia **MIT**. |
| Nombre «Kinora», logo, identidad visual | **No**. Son marcas de Kinora. |
| Diseño e interfaz (`src/`, estilos, `index.html`, `public/assets/`) | **No**. Todos los derechos reservados. |
| Resto del código (`server.py`, `web/`, `worker/`, `scripts/`, `deploy/`) | Solo para leerlo y contribuir. Todos los derechos reservados. |

Puedes usar los proveedores en tu propio proyecto, siempre que tenga **otro nombre y otro
diseño** y no se presente como Kinora ni como afiliado a Kinora.

## Aviso legal

Kinora no aloja ni almacena archivos de video. Indexa y reproduce contenido que terceros
publican en internet. Los derechos de las obras pertenecen a sus titulares. Si eres titular
y quieres retirar un contenido, escribe a **contact@kinora.com.co** con el asunto
«Kinora – Derechos de autor».

Este producto usa la API de TMDB, pero no está avalado ni certificado por TMDB.

Más información: [Términos y condiciones](https://kinora.com.co/terms.html) ·
[Política de privacidad](https://kinora.com.co/privacy.html).

## Contacto y seguridad

- Sitio: **https://kinora.com.co**
- Correo: **contact@kinora.com.co**
- ¿Encontraste una vulnerabilidad? No abras un *issue* público: escríbenos al correo
  con el asunto «Kinora – Seguridad».
