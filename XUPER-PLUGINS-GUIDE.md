# Guía de plugins de xuper-plugin para Kinora

Guía de trabajo para portar ideas y fuentes de los plugins de
[`xuper-plugin`](https://github.com/xuper-plugin) a Kinora. Los repos son
plugins de Kino escritos en JavaScript; Kinora usa Python, así que se porta la
lógica del protocolo y se escribe código propio.

## Reglas

- Mantener Python 3.10 o superior. No agregar dependencias nuevas.
- Respetar la validación de hosts de Kinora (`streams.hls_local._host_ok`).
- No copiar código de repos sin licencia. Si el repo no tiene `LICENSE`, se
  estudia la API y se escribe una implementación propia.
- Los plugins con secretos sellados o vault cifrado no se portan sin las claves.
- Excluir canales para adultos del catálogo general.
- Actualizar `.env.example` cuando se agregue un interruptor nuevo.
- Probar con `py -3 -m unittest tests.test_...` y revisar `git diff --check`.
- No hacer commit ni push sin pedido explícito.

## Fases

### Fase 1 — TV en vivo (completada, dic-2026)

Portar dos fuentes de TV en vivo a la sección TV de Kinora.

- [x] **TV en Vivo** (`kino-plugin-tvenvivo`, Apache-2.0): 86 canales
  (sin los 2 de adultos), catálogo fijo y resolución por `core.php` →
  `stream.php` → manifiesto HLS. No requiere WebView.
- [x] **CablevisionHD** (`kino-plugin-cablevisionhd`, Apache-2.0): 68 canales
  desde la portada del sitio, con opciones de señal por canal. Resolución por
  `SOURCES` → iframe → reproductor → HLS.

Resultado: `streams/tvenvivo.py` y `streams/cablevisionhd.py` cableados en
`server.py` (`/api/tv/play`, catálogo y `playable`). Interruptores:
`KINORA_TVENVIVO_ENABLED` y `KINORA_CABLEVISION_ENABLED` (activos por defecto).

Verificación en vivo: catálogo con 86 y 68 canales; Caracol y Telefe resolvieron
manifiesto HLS y primer segmento válidos.

Pendiente de comprobar en la app: abrir `/api/tv/catalog` y reproducir un
canal de cada fuente desde el navegador (el proxy `/api/hls` no se probó aquí).

### Fase 2 — Cinebetix VOD con la cookie de Epic TV (implementada; cookie vencida)

Revisado `kino-plugin-moviebox` (Apache-2.0). El camino web actual ya **no usa
`X-Bettix-Key`**: pide la cookie `bx_web` (la misma de Epic TV) más `Referer` y
`Origin` de cinebetix.com. La API VOD es `api/vod/sources` y cada fuente
`embedUrl` entrega `{streams:[{url,...}]}`; la fuente `isDirect` es MP4.

- [x] `streams/providers/cinebetix.py`: resuelve películas y episodios por TMDB,
  prefiere HLS, deja el MP4 directo como último recurso y no manda la cookie a
  CDNs externos. Registrado en la cadena latina de `streams/registry.py`.
- [x] Interruptor `KINORA_CINEBETIX_VOD_ENABLED` (activo por defecto). Sin
  cookie devuelve `cinebetix_no_cookie`; con 401 devuelve
  `cinebetix_cookie_expired`; con 403 del borde, `cinebetix_blocked`.
- [x] **403 del borde y cabeceras de navegador** (dic-2026): Cinebetix responde
  403 HTML a un cliente sin `Sec-Fetch-Dest`, `Sec-Fetch-Mode` y `Sec-Fetch-Site`;
  con cabeceras de XHR de navegador la petición llega a la API y responde 401
  `HUMAN_VERIFICATION_REQUIRED` si el pase `bx_web` venció (dura 24 h).
  **TLS/UA (dic-2026):** con una `bx_web` válida, `requests` plano devuelve 401
  y `curl_cffi` con UA Android/Edge también; sólo pasa `curl_cffi` con UA de
  Chrome de escritorio (probadas 131/137/143/159). Por eso `cinebetix.py`,
  `epic_tv.py` y `bettixfullhd.py` usan `streams.http_client` (curl_cffi,
  `impersonate="chrome131"`, UA Chrome/137) y ya no `guarded_requests` con UA
  Android. La puerta es Turnstile en `POST /api/humano/web`: no se salta desde
  el servidor; hay que refrescar la cookie en Chrome.
- [x] **Origen del contenido** (dic-2026): `cinebetix.com` y
  `api-tv.cinebetix.com` comparten IP (148.113.203.221) y el frontend completo
  se sirve sin Turnstile en `api-tv.cinebetix.com` (cualquier ruta desconocida,
  p. ej. `/openapi.json`, devuelve el HTML de la app con sus JS).
  - **Bettix Full FHD** (`/api/bfhd/*`): catálogo propio de ~42.000 títulos
    (`home`, `list`, `search`, `title`, `by-tmdb`, `play`, `humano`), con
    equivalencia TMDB (`by-tmdb?tmdbId=…&tipo=movie|tv`). `play` devuelve MP4
    firmados (`qualities[].url` / `urlVps`) que redirigen al CDN propio; el
    catálogo exige `bx_web` válido; reproducir exige además `bx_humano` (4 h),
    que la misma verificación web entrega junto con `bx_web` (misma sesión de
    Chrome). Si falta, `play` responde 403 `HUMANO_REQUERIDO`. Es el candidato
    a provider VOD propio, aparte de `epic_tv`.
  - **Shorts / dramabx** (`/api/dramabx/*`): catálogo `web.json`, `detail` y
    `resolve` exigen una API key que solo inyecta el servidor; `stream.m3u8`
    funciona con el token `btx_sec_*` del capítulo: 302 a
    `v-mps.crazymaplestudios.com` (Cloudflare → Alibaba OSS), HLS MPEG-TS sin
    cifrar (`206 video/mp2t`). No está indexado por TMDB; no encaja como
    provider de películas/series sin una sección aparte.
- [x] **Provider `bettixfullhd`** (dic-2026, apagado por defecto):
  `streams/providers/bettixfullhd.py` resuelve por TMDB con
  `/api/bfhd/by-tmdb` → `/api/bfhd/title` (series y `partes`) → `/api/bfhd/play`.
  Las partes secundarias se piden solo si la principal no resuelve el capítulo y
  se omiten si fallan; la concatenación de T1 solo usa entradas `season: 1`
  (nunca mezcla la temporada 2).
  Devuelve MP4 (`qualities[].url`/`urlVps`) con cabeceras de navegador y cookie
  vía `stream_headers` (solo a hosts de Cinebetix). Interruptor
  `KINORA_BETTIXFULLHD_VOD_ENABLED` (0 por defecto; fuera de la cadena hasta
  ponerlo en 1). Pruebas unitarias con respuestas simuladas.
- [x] **Cookie y sincronización automática** (dic-2026):
  `scripts/epic_cookie_sync.py` abre Chrome con ventana real fuera de pantalla
  (`--window-position=-32000,-32000`, nunca headless), perfil dedicado y CDP por
  localhost; espera a que Turnstile de la portada se resuelva solo, extrae
  `bx_web` (24 h) y `bx_humano` (4 h), valida con `curl_cffi` + UA Chrome de
  escritorio y escribe la cabecera Cookie completa en `data/epic_cookie.txt`
  sin imprimir valores. Si falta `bx_humano` o vence pronto, limpia los pases y
  recarga para renovar ambos. Uso:
  `py -3 scripts/epic_cookie_sync.py` (opciones `--timeout`, `--output`,
  `--browser`, `--profile`, `--fresh-profile`). Programar cada 2 h (antes de las
  4 h de `bx_humano`), p. ej. con Programador de tareas:
  `schtasks /Create /SC HOURLY /MO 2 /TN "Kinora Epic Cookie" /TR "cmd /c cd /d C:\ruta\a\kinora-repo && py -3 scripts\epic_cookie_sync.py" /F`.
- [x] **Verificación en vivo (dic-2026)**: con la cookie del helper, Epic TV
  devolvió 7 columnas de canales; Cinebetix resolvió película 550 (HLS);
  Bettix Full FHD resolvió película 550 y serie 1396 T1E1 (MP4, con
  `bx_humano`). `probe_providers` dio `ok: true`. El flag
  `KINORA_BETTIXFULLHD_VOD_ENABLED` sigue en 0 por defecto; ponerlo en 1 para
  activarlo.
- [ ] **VM / login**: `/api/auth/login` también está detrás de `bx_web`; la VM
  Ubuntu sin GUI no puede iniciar sesión ni pasar Turnstile (Chrome headless se
  queda en la puerta). El helper debe correr en el PC con Chrome y copiar
  `data/epic_cookie.txt` a la VM si el servidor está allí (o usar una ruta
  compartida con `KINORA_EPIC_COOKIE_FILE`).

### Fase 3 — Deportes en vivo (Nuvio Sports implementado; falta prueba en la app)

- [x] **Nuvio Sports** (`kino-plugin-nuvio-sports` v1.1.3, Apache-2.0):
  `streams/nuvio_sports.py` consume el addon `https://nuviosports.xyz/<config base64url>`:
  catálogos por categoría (`live`, `upcoming`, deportes, `networks`), paginación con
  `/skip=N` y `/stream/tv/<ref>.json`. Ordena las copias por idioma y `score`; si un
  canal se reabre en menos de 2 minutos, la copia servida queda mala 10 minutos y se
  usa la siguiente. Interruptor `KINORA_NUVIO_SPORTS_ENABLED` y ajustes
  `KINORA_NUVIO_SPORTS_LANGUAGES`, `..._SPORTS`, `..._TEAMS` y `..._TIMEZONE`.
- [x] Verificación en vivo (dic-2026): los 16 catálogos responden (live 56,
  upcoming 175, football 157, networks más de 300, etc.); un evento en vivo devolvió
  7 copias y `resolve` validó el manifiesto con 200 y `#EXTM3U`. Antes de devolver
  una copia se comprueba el manifiesto; si falla, pasa a la siguiente. Algunos
  canales 24/7 no devolvieron copias en ese momento y el addon puede dar timeout:
  se conserva la última copia del catálogo.
- [x] **RBLive** y **AK47 Sports** sondeados: el sitio de RBLive y los hosts de datos
  responden 200, pero RBLive usa protobuf con token y captura por WebView
  (`kino.browser.capture`); AK47 Sports descifra `sports.txt` con una clave AES
  sellada en el manifiesto (`secrets.aesKey`) y Firebase Remote Config. No se
  integran en esta fase: requieren captura de navegador o la clave sellada.
- [x] Canales 24/7 de Nuvio: el addon devolvió 0 copias en los 6 canales
  probados (dic-2026). Quedan excluidos del catálogo por defecto con
  `KINORA_NUVIO_SPORTS_NETWORKS_ENABLED=0`; al activarlos vuelven las 9 páginas
  y los 878 canales. Sin ellos el catálogo baja a 433 canales en 13 categorías
  y tarda ~1,8 s en frío.
- [ ] Comprobar en la app: `/api/tv/catalog?language=es` muestra las categorías
  «Nuvio Sports · …» y un evento se reproduce por `/api/tv/play`.
- **Crexify** y **OleadaTV**: no integrar sin las claves selladas/vault.

### Fase 4 — VOD nuevo (KingRed y HDFull implementados)

- [x] **KingRed** (`kino-plugin-kingred` 0.4.0, sin licencia visible;
  implementación propia): `streams/providers/kingred.py` pide un token anónimo
  a Firebase Identity Toolkit y descarga `SourcesM/<tmdb>.json` o
  `SourcesT/<tmdb>.json` de Firebase Storage. Limpia prefijos `token::`, ordena
  por idioma (primero el pedido) y hosters directos, prueba las copias con los
  resolutores de hosters y valida el manifiesto antes de devolver. Cadenas
  `es`, `es-ES` y `sub`; interruptor `KINORA_KINGRED_VOD_ENABLED`.
- [x] **HDFull** (`kino-plugin-hdfull`, sin licencia visible; implementación
  propia): `streams/providers/hdfull.py` descarga `catalog.json` del release
  (caché 6 h), parsea las cadenas de películas y series por TMDB y elige la
  copia por idioma y hoster (Vidmoly, Streamtape, Mixdrop, Vidoza, Gamovideo).
  Resuelve con `hosters` y un extractor propio de Vidmoly. Cadenas `es`,
  `es-ES` y `sub`; interruptor `KINORA_HDFULL_VOD_ENABLED`.
- [x] Verificación en vivo (dic-2026): KingRed película TMDB 550 y episodio
  1396 1x2 devolvieron HLS con `validate_stream` OK; HDFull películas TMDB
  1368337 y 550 devolvieron HLS válido, y las series 345397 1x1 y 1396 1x3
  devolvieron HLS/MP4 (una copia muerta de 1396 1x2 cayó a `hdfull_no_source`).
- [ ] Comprobar en la app que ambos providers se eligen en la cadena y
  reproducen desde el player.

### Fase 4b — RetroTVE y hosters nuevos (implementado, dic-2026)

- [x] **RetroTVE** (`retrotve.com`, tema DooPlay/WordPress, sin licencia
  visible; implementación propia): `streams/providers/retrotve.py` busca la
  ficha por TMDB (`/serie/{slug}/` o `/pelicula/{slug}/`), encuentra el
  episodio en `/seriestv/{slug}-{s}x{e}/`, recorre los `trembed` (incluidos los
  iframes escapados) y valida cada hoster con el Referer de su embed. Cadena
  latina, interruptor `KINORA_RETROTVE_VOD_ENABLED`.
- [x] **SendVid** y **YourUpload**: nuevos resolutores en
  `streams/providers/hosters.py`. SendVid lee `og:video`/`video_source` y
  devuelve el MP4 firmado. YourUpload lee `og:video`/`file` (`vidcache.net:8161`)
  y sigue el redirect a `sNNN.vidcache.net:8166`; ambos hosts y puertos
  8161/8166 (solo `vidcache.net`) están permitidos en `streams/hls_local.py`.
- [x] Verificación en vivo (dic-2026): **Daria (TMDB 2131) 1x1** resolvió por
  YourUpload (MP4 validado) y **1x2** por SendVid; la cadena `_try_one_provider`
  devolvió `validated=True` y el MP4 volvió a validar OK. StreamWish con
  `audinifer.com` (JSON de SoloLatino) ya estaba en `STREAMWISH_MIRRORS` y
  resolvió HLS válido.
- [ ] **VidHide / VidHigh**: el reproductor ahora vive en `vidhigh-stream.com`
  con API `/api/stream` y `/api/stream/tracking` cifrada (AES); el scraper no
  obtiene el MP4 directo. Pendiente descifrar el flujo.
- [ ] **Gnula / Powwideo** (JSON): solo exponen DASH (`manifest.mpd`); Kinora
  reproduce HLS/MP4, así que no se integran. **MovieMaster** usa API cifrada
  (`money-player`, `api-encrypted`); pendiente.
- [x] **Reproducción E2E de Daria (dic-2026)**: `bootstrap` → `/api/stream` →
  `/api/hls` con cabeceras de navegador y cookie. RetroTVE 1x1 y 1x2 devolvieron
  MP4 completo de YourUpload (~98 MB y ~95 MB), con `206 video/mp4`, `ftyp` y
  seek por Range. La cadena normal con `videoapi` siguió master → media →
  segmento MPEG-TS (`206`, sync `0x47`).
- [x] **Placeholders de hosters**: SendVid devuelve un MP4 genérico de 5 s y
  ~36 KB ("This video is temporarily unavailable") cuando la copia no existe;
  YourUpload devuelve `/embed/novideo.mp4` en Daria 1x3–1x6. RetroTVE descarta
  ambos y, si no hay copia real, Kinora cae a otro provider (p. ej. `videoapi`).

### Fase 4c — MoonGetter (revisado, dic-2026)

Revisado https://github.com/darkryh/MoonGetter (Kotlin KMP, MIT). Sus ~30
extractores son casi todos hosters que Kinora ya resuelve (VOE, StreamWish,
Streamtape, Doodstream, Mixdrop, Vidhide, LuluStream, Uqload, FileMoon,
Sendvid, YourUpload, Vimeos). Lo aprovechable:

- [x] **Byse** (**apagado por defecto**; se enciende con `STREAM_BYSE=1` solo para
  pruebas, porque su cálculo ocupa la CPU) (byseraguci, byse*.com, filemoon): ni Kinora ni `n1mwq` lo
  resolvían (su API pide captcha en cliente). Flujo implementado en
  `hosters.resolve_byse` (details → settings → challenge/attest con firma
  ECDSA P-256 → captcha PoW → verify → playback AES-256-GCM) y en
  `streams/hoster_gate.py` (`byse_pow`, `byse_fingerprint`, `byse_attest`).
  Obligatorias: `Accept: */*` y cabeceras `Sec-Fetch-*`/`X-Requested-With`.
  El CDN exige el UA móvil del player (SamsungBrowser) y devuelve 404 con el
  UA Chrome; `streams/host_headers.py` guarda las cabeceras por host para que
  validación y proxy (`service._stream_items`, `validate_stream`) las apliquen
  aunque el provider solo devuelva URLs. `n1mwq` ahora prueba Byse para
  `byseraguci`.
- [x] **Listas de mirrors** actualizadas con los dominios del registro de
  MoonGetter: StreamWish, Vidhide, Doodstream, LuluStream, Streamtape,
  Mixdrop y hosts Byse.
- [x] **Hexload y Savefiles**: sí aparecen en Latanime (y DoramasYT saltaba
  Savefiles). `resolve_hexload` hace POST al formulario `/download`
  (`op=download3`) y lee el JSON `result.url`; `resolve_savefiles` hace POST
  a `/dl` (`op=embed`, `file_code`) y lee `sources[].src`; `streamhls.to`
  ahora se enruta a Savefiles. Verificado en vivo: Hexload devolvió un MP4
  validado; Savefiles devolvió el HLS del player, pero su CDN
  (`s4.savefiles.com`) contestó 404 desde esta red en dos enlaces de Latanime.
- [x] **Mixdrop**: el CDN (`mxcontent.net`) exige el Origin/Referer del mirror y
  no el del portal; `resolve_mixdrop` usa el origen de la URL y guarda esas
  cabeceras en `host_headers` (validado en vivo con `mixdrop.top` y `mxdrop.to`).
- [x] **Dood/Streamtape sin extensión**: `is_extensionless_mp4` (en
  `validate.py`) reconoce sus CDN MP4 y evita validarlos como HLS.
- [ ] **Hosteres solo de descarga** (MEGA, Google Drive, MediaFire, Pixeldrain,
  Fireload, RPMStream, 1CloudFile, 1fichier, GoFile): MoonGetter los soporta,
  pero no aparecen en los agregadores revisados de Kinora; sin uso por ahora.
- [x] Verificación en vivo (dic-2026): `byseraguci` (embed `56aq1w0g5c4m`) y
  `bysekoze` devolvieron HLS; `validate_stream` dio OK con el UA móvil de
  `host_headers` y falla con el UA Chrome. La descarga de segmentos por el
  proxy no se probó desde la app.

### Fase 4d — BRFlix (portugués, implementado, dic-2026)

- [x] **BRFlix** (`brflix.lat`, sin licencia visible; implementación propia):
  `streams/providers/brflix.py` pide la cookie `brflix_pv` a la home, llama a
  `/zeus-resolve?mediaType=movie|tv&tmdbId=<id>[&season=S&episode=E]` con
  `X-Brflix-Enc: 1` y descifra el `payload` (`iv:tag:cipher`, AES-256-GCM con
  la clave pública del cliente). De `candidates[]` usa `rawUrl` (o reconstruye
  `/dynamic-proxy/<host>/<path>`) y solo devuelve las copias `dubbed: true`
  (audio en portugués). El MP4 de Titan llega por `http://` y se sube a
  `https://`. Cadena `pt-BR` (y `pt`), primer lugar; sin interruptor.
- [x] CDN directos verificados (dic-2026): **Pulse** (`image1.hcwlxn.com`,
  HLS), **Nova** (`prod-gg.niftyvaughanhighball.com`, HLS) y **Titan**
  (`cdn.giripocapia.lat`, MP4). Responden 200 sin proxy ni Referer.
  **Echo** (`79f7a/b/c.9ljp.com`, CloudFront) da el manifiesto directo, pero
  sus segmentos `.ts` contestan 403 (firma del proxy); el provider lo entrega
  por `/dynamic-proxy/` de BRFlix (funciona sin cookie) y lo deja detrás de
  los CDN directos. **Spark** (`/embedplayer-proxy/`) depende del proxy del
  sitio con segmentos ofuscados; se descarta. `https://srv224.com/zpWZ...` no
  es un video: es el tag VAST de AdEra que la web muestra antes del player.
- [x] Verificación en vivo (dic-2026): TMDB 550 y 27205 (película) y 1399/1396
  1x1 (serie) devolvieron candidatos doblados; los HLS de Pulse y Nova, el MP4
  de Titan y Echo por `/dynamic-proxy/` validaron con `validate_stream`.
- [ ] Comprobar en la app que el selector `pt-BR` elige `brflix` y reproduce.

### Fase 4e — Pobreflix (portugués, implementado, dic-2026)

- [x] **Pobreflix** (`pobreflixz.live`, WordPress `pobreflix-v10-7-0-seo-pro`,
  sin licencia visible; implementación propia): `streams/providers/pobreflix.py`
  usa el reproductor directo que aparece en el scrape de la ficha,
  `v2.watchplay.shop`: `/movie/<tmdb>` o `/tvshow/<tmdb>/<s>/<e>`. Su HTML trae
  `window.MyPlayerAudio="Dublado"` y `createMyPlayer({url:"https://…m3u8"})`
  (URL firmada con `md5`/`expires`). Cadena `pt-BR` (y `pt`) detrás de `brflix`;
  sin interruptor.
- [x] El CDN de watchplay (`vid7102402.hclod.qzz.io`) valida con
  `Referer: https://v2.watchplay.shop/`; sin él responde 403. El provider devuelve
  ese `ref_url` y solo acepta audio doblado (rechaza «Legendado»).
- [x] La ficha de Pobreflix usa `/wp-json/api/v1/player-provider` (necesita
  `post_id` de la página) y devuelve iframes `myembed.biz` (ahora aparcado) y
  `superflixapi.boats` (redirige a una pasarela con anuncios). El scrape también
  vio `embed.vidrift.net`, pero es audio inglés con subtítulos en portugués
  (`lang: "en"`, `orionDubs: []`), así que no sirve para `pt-BR`.
- [x] Verificación en vivo (dic-2026): TMDB 550, 693134 y 27205 (películas) y
  5920 1x1, 1x2, 2x1 y 7x1, 1396 1x2 y 1399 1x1 (series) devolvieron HLS
  «Dublado» y validaron con `validate_stream` usando el Referer de watchplay.
- [ ] Comprobar en la app que el selector `pt-BR` elige `pobreflix` y reproduce.

### Fase 4f — Redecanais (portugués, implementado, dic-2026)

- [x] **Redecanais** (`redecanais.id`, sin licencia visible; implementación
  propia): `streams/providers/redecanais.py` resuelve por TMDB id sin navegador.
  Busca el título en el mapa público del sitio (`/final_mapafilmes.txt` para
  películas, `/final_mapa.txt` para series) y solo usa entradas «Dublado» o
  «Nacional»; en series toma el enlace «Dublado» de cada episodio. La página
  lleva a `/embed.php?vid=…` y al reproductor `/player3/server.php`. El
  provider arma el token de `POST /player3/serverforms.api` (ofuscación XOR
  reversible con tabla fija de 256 B y clave de 16 B), envía las dos cabeceras
  que añade el service worker (`x-requested-with: RC-Site-Requests` y
  `h31ffadrg3bb7: h31ffadrg3fj345a`; sin ellas el borde responde 521), abre el
  sobre `{rcEnvelope, key, data}` y pide el `rctoken` al decoder
  (`/player3/rc-player/player/dist/jquery.videojs.4.5.2.api`). De las
  constantes `VIDEO_URL_POST_BASE64_*` salen el `vod` y sus variantes (MP4
  firmado por IP). Cadena `pt-BR` (y `pt`) detrás de `pobreflix`; sin
  interruptor.
- [x] El CDN `*.null-null.shop` exige las mismas dos cabeceras del service
  worker; sin ellas contesta 404. El provider devuelve `stream_headers` con
  esas cabeceras, así que Kinora entrega el MP4 por su proxy.
- [x] Verificación en vivo (dic-2026): película «Matrix» (Dublado, 1999) y
  episodio «Breaking Bad» 1x1 (Dublado) devolvieron URLs directas con Range
  206 `video/mp4` (`ftypisom`).
- [ ] Comprobar en la app que el selector `pt-BR` elige `redecanais` y reproduce.

### Fase 4g — Cinemaos (inglés y francés, implementado, dic-2026)

- [x] **Cinemaos** (`cinemaos.in`, espejo del mismo sitio que `cinemaos.tech`,
  que está detrás de Turnstile; sin licencia visible; implementación propia):
  `streams/providers/cinemaos.py` resuelve por TMDB id sin navegador. La ficha
  `/watch/movie/<tmdb>` o `/watch/tv/<tmdb>?season=S&episode=E` trae el
  `scrapeToken` y el `imdb_id` en el RSC de Next.js. Con ellos se firma
  `GET /api/relay/scrape?type=…&tmdbId=…&imdbId=…&t=…&ry=…&secret=…&_st=…&scraper=…`:
  `secret` es un HMAC-SHA256 encadenado sobre
  `tmdbId:<id>[|imdbId:<tt>][|seasonId:<s>|episodeId:<e>]`.
- [x] La respuesta de cada scraper viene cifrada (`data.encrypted`, `cin`,
  `mao`, `salt`, `version`): PBKDF2-HMAC-SHA256 (100.000 iteraciones con la
  clave pública del cliente) → AES-256-GCM (`cin` es el IV; `encrypted+mao`
  el texto cifrado con etiqueta). El JSON descifrado trae `sources` con URL,
  tipo (`hls`/`mp4`/`dash`), calidad e idioma.
- [x] Scrapers usados: `mb2` (MovieBox MP4), `f8` (Bolt HLS) y `nx` (Nxsha
  HLS/DASH). En inglés se filtra por etiqueta explícita (`langCode` en/eng o
  `language` English) y por las pistas `LANGUAGE="en"` de los masters
  multi-audio de Nxsha. En francés se aceptan etiquetas `fr`, masters HLS con
  pista `LANGUAGE="fr"` (p. ej. «Neo Pure») y fuentes «OST/Original» cuando
  TMDB dice que la obra se rodó en francés. Las fuentes DASH (como el «French
  Dub» de Neo Ultra) se descartan porque el player no reproduce MPD.
- [x] Sin `ref_url` y con el CDN de MovieBox (`*.hakunaymatata.com`) en la
  lista sin `Referer` de `hls_local`: ese CDN contesta 429 a cualquier
  `Referer`, y el proxy manda por defecto el del propio host. Los hosts se
  marcan con `trust_host` para el proxy.
- [x] Registro: cadena `en` (tras `vidzee`) y cadena `fr` (tras `voiranime`),
  alias `cinemaos.tech`/`cinemaos.in`, `_ID_BASED_PROVIDERS`, `_ids_for_provider`
  (solo TMDB numérico) y `_ENGLISH_VERIFIED` (filtra el audio por etiqueta).
  Interruptor opcional `CINEMAOS_BASE_URL` (por defecto `https://cinemaos.in`).
- [x] Verificación en vivo (dic-2026): película 550 y serie 256726 1x2 en
  inglés; película 550 e «Intouchables» (77338) en francés; candidatos
  validados con `validate_stream` (MovieBox MP4, Bolt HLS, Nxsha HLS).
- [ ] Comprobar en la app que el selector EN/FR elige `cinemaos` y reproduce.

### Fase 4h — JtgFlix (inglés, implementado, dic-2026)

- [x] **JtgFlix** (`jtgflix.xyz`): la ficha es un agregador de iframes Next.js;
  su `/api/playback-source` exige Turnstile y no se usa. `streams/providers/jtgflix.py`
  consulta en paralelo por TMDB id los dos servidores de su lista que responden
  sin navegador y entregan HLS inglés:
  - **Cinezo Live / Helium** por su backend Jennifer (Punkflix):
    `GET https://punkflix.net/movie/<tmdb>.json` o `/tv/<tmdb>/<s>/<e>.json`
    (Referer `https://player.cinezo.live/`). El master multi-audio se acepta si
    declara `LANGUAGE="en"`; si solo trae `und`/una pista, se acepta cuando
    TMDB dice que la obra se rodó en inglés. Los otros backends de Cinezo
    (VidGold, Yenime, Flikhub) daban 404/403 desde el servidor en dic-2026.
  - **VidBolt** (`vidbolt.xyz`): la ficha `/movie/<tmdb>` o `/tv/<tmdb>/<s>/<e>`
    trae `window.__vbTok`; con ese token y una sesión con cookies se llama a
    `GET /api/resolve?type=…&id=…[&season=…&episode=…]&hevc=0` y se toma el
    master HLS con `LANGUAGE="en"` (se descartan las fuentes `separate` 4K).
- [x] CDN y cabeceras: `media.punkflix.net` exige `Referer:
  https://player.cinezo.live/`; `api.vidbolt.cymru` e `img.vidbolt.cymru`
  exigen `Referer: https://vidbolt.xyz/`. Ambos dominios quedan en
  `hls_local._DEFAULT_ALLOW_SUFFIXES` y en las tablas de Referer
  (`hls_local._REFERER_BY_SUFFIX` y `streams/referers._BY_HOST`). El provider
  devuelve `ref_url=""` y `stream_headers={"Sec-Fetch-Dest": "empty"}` porque
  `curl_cffi` manda `Sec-Fetch-Dest: document` por defecto y el CDN de VidBolt
  contesta 404.
- [x] Descartados del scrape de jtgflix: `vidlink` (solo DASH), `streamingnow`
  y `multiembed` (Turnstile en el reproductor), `vidcore` (su web prohíbe el
  acceso automático) y los que ya estaban en la cadena EN (`vidup`, `vidfast`,
  `vidnest`, `vidsrc`, `cinemaos`).
- [x] Registro: cadena `en` (tras `cinemaos`), alias `jtgflix.xyz`,
  `_ID_BASED_PROVIDERS`, `_ids_for_provider` (solo TMDB numérico) y
  `_ENGLISH_VERIFIED`. Sin interruptor nuevo.
- [ ] Comprobar en la app que el selector EN elige `jtgflix` y reproduce.

### Fase 5 — Referencias y extras

- **Kino Resolver**: revisar resolutores de hosters que falten en Kinora.
- **PalacioHD** / **PluvioHD** / **CNCVerse**: puentes Stremio; evaluar solo
  si falta alguna fuente concreta.
- **TVall**: ya usa ZicoTV, que Kinora tiene; sirve como idea de catálogo
  dinámico con recetas.

## Descartados o duplicados

- **SuperTV**: sonda de Kinora (`tools/supertv_probe.py`) vio solo 1 de 41
  cuentas viva. No integrar.
- **Eclipsia, Multicine, MoviePlus, PelisPedia, SeriesFlix, CuevaPro, etc.**:
  se solapan con providers existentes.
- **MegaVideo**: aún en preparación.
- **Contenido adulto** (`mubis`, `redtube`, `hentaimama`, `adultvideo`): fuera
  del catálogo general.

## Verificación por fase

1. Pruebas unitarias del módulo nuevo y del cableado en `server.py`.
2. Prueba en vivo de catálogo y de al menos un canal por fuente.
3. `py -3 -m compileall -q streams server.py tests/...`
4. `git diff --check` sin errores.
