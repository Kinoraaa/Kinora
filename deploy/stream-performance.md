# Streams en una VM pequeña

La resolución mantiene la comprobación del título, disponibilidad y duración.
Ahora comprueba candidatos hasta encontrar uno válido por variante de audio;
los mirrors adicionales del mismo audio no retrasan esa respuesta. Si uno está
muerto o corresponde a otro contenido, continúa con el siguiente.
Cuando el manifiesto VOD ya leído contiene la duración completa, la validación
del metraje la reutiliza.

La reproducción comparte un máximo de 32 hilos de proveedores por defecto
(`STREAM_PROVIDER_WORKERS`). Cada búsqueda arranca hasta ocho proveedores
(`STREAM_FIRST_WAVE`) y añade dos ante un fallo o tras 0,35 s
(`STREAM_WAVE_SIZE` y `STREAM_WAVE_SEC`). Pueden quedar hasta 14 en curso
(`STREAM_PROVIDER_PER_LOOKUP`). Si solo se configura la primera tanda, el
tope es esa tanda más una ampliación.

Las búsquedas internas de fichas, embeds y mirrors comparten 16 hilos
(`STREAM_DISCOVERY_WORKERS`). La validación comparte otros 12
(`STREAM_VALIDATION_WORKERS`). Cada grupo prueba normalmente hasta tres
candidatos a la vez y cancela el trabajo restante al obtener un resultado.
Cuando se agotan las plazas, el resolver avanza con su propio hilo.

Cada proveedor dispone de hasta 16 s salvo un límite propio más corto
(`STREAM_PROVIDER_ATTEMPT_SEC`). Requests y curl_cffi comprueban el plazo
antes y después de cada petición. Las conexiones tienen un tope de 4 s
(`STREAM_CONNECT_TIMEOUT`). La cancelación de tareas activas es cooperativa.
Una lectura de red en curso puede tardar hasta su timeout.

Los wrappers legacy y las fuentes con fallos de red o bloqueos recurrentes
quedan en reserva. El orden se reajusta con resultados reales. La ausencia
de un título individual no se cuenta como fallo de salud del proveedor.
Las peticiones del cliente compartido se recortan al plazo de la búsqueda.

`STREAM_PROVIDER_DEADLINE_SEC` fija un presupuesto de 40 s por defecto.
Incluye la espera de una consulta en curso y comparte el tiempo entre el
idioma pedido y su alternativa latino ↔ castellano. En películas se reservan
hasta 10 s o un tercio del plazo disponible, lo que sea menor. En series, el
límite es de 12 s o el 40 % del plazo disponible.
Un timeout sigue siendo reintentable y no se almacena como falta de catálogo.

Las precargas usan hasta cuatro hilos de proveedores separados de la
reproducción y un plazo máximo de 18 s. `STREAM_PREFETCH_WORKERS=1` y
`STREAM_PREFETCH_PENDING=8` limitan los trabajos completos y su cola.
Las precargas duplicadas se agrupan y el exceso se omite.

La caché de streams se consulta antes de detectar anime. La clasificación
exitosa se conserva una hora por serie (máximo 1.000 entradas); errores HTTP
no se memorizan como clasificaciones negativas. La firma pública de reproducción
se genera al responder al navegador, por separado de la caché del proveedor.

Cada búsqueda registra una línea `[stream] lookup` en JSON. El campo `trace`
correlaciona las búsquedas del mismo reproductor, y `origin` distingue
precarga, reproducción, reintento y cambio de proveedor. `outcome` y
`duration_ms` permiten comparar intentos aunque HTTP siga devolviendo 200.
`resolution` identifica si se usó una búsqueda nueva, la caché o si se
agotó el plazo esperando otra consulta.

## Compresión

El proxy no transcodifica: transmite los bytes del vídeo del proveedor. Gzip
no sustituye a un códec ni baja su bitrate. Reconvertir películas en esta VM
añadiría CPU y latencia. El cliente de proveedores ya acepta gzip/deflate para
HTML. La configuración de Nginx en el repositorio no demuestra qué compresión
está habilitada en producción; verificar cabeceras de CSS/JS/HTML antes de
cambiarla. Si falta, habilitar gzip de texto con nivel bajo en Nginx, no para
MP4/TS ni application/octet-stream. No se modifica Nginx automáticamente.

## Acceso a TV y reproducción

Los JSON de fuentes viven en el servidor. El catálogo público entrega nombres,
logos, categorías e identificadores. El inicio emite un permiso opaco de
60 segundos vinculado a la cookie del navegador, al origen, a la red
(IPv4 exacta o IPv6 /64) y a la sesión de cuenta cuando existe. Tras el
primer uso, dura hasta 8 horas con 15 minutos máximos de inactividad.
Un cambio de red requiere iniciar de nuevo. Reiniciar Python revoca los permisos.

`/api/hls` cifra las URLs internas y firma la ruta, el rol, el permiso y la
caducidad de cada enlace derivado. Los segmentos en vivo tienen firmas de
120 segundos. Los manifiestos reutilizables y segmentos VOD tienen firmas de
hasta 8 horas para permitir búsquedas dentro del video. Todos siguen sujetos
al permiso activo, la cookie y el origen. Las descargas requieren el permiso
raíz de una película o serie.

El reproductor llama a `POST /api/session/bootstrap` desde el documento.
Solo ese endpoint firma la cookie de media y entrega un nonce de 60 segundos.
Web Crypto calcula su SHA-256 y el servidor consume el nonce una sola vez,
vinculado a la cookie, la red y el origen. El catálogo sigue siendo público.
`/api/stream` y `/api/tv/play` requieren cookie, desafío, referrer de documento y
Fetch Metadata coherente. El primer acceso a HLS activa el permiso una sola
vez. La misma sesión puede volver a leer listas y pedir rangos con el límite
por permiso. `KINORA_MEDIA_ALLOW_HEADERLESS=1` admite temporalmente HLS nativo
sin Fetch Metadata cuando el primer acceso tiene referrer de documento.

Las búsquedas de fuentes, el inicio de TV y las precargas comparten un máximo
de 24 solicitudes por minuto por red y 12 por cookie, además de los límites
por ruta. La precarga requiere una sesión de reproducción y una cuenta con
la cuota de invitado activa. Se admiten hasta 16 títulos
distintos por red y minuto, y 18 solicitudes por cuenta y minuto con tope de
90 por hora. Cada permiso admite 30 listas por minuto con ráfaga de 8 y
360 segmentos por minuto con ráfaga de 96.
`KINORA_MEDIA_REQUIRE_LOGIN=1`, el valor predeterminado, exige una cuenta
después de emitir permisos para tres contenidos distintos. Una película,
un capítulo o un canal cuenta como un contenido. Las repeticiones y cambios
de proveedor reutilizan el mismo cupo. SQLite conserva la cuota entre
reinicios. La cookie dura 90 días y hay un máximo adicional de 12 altas
de contenidos por red y día para limitar la rotación de cookies. Las cuentas
admiten cuatro dispositivos activos. Un `0` explícito conserva el acceso
invitado sin cuota de contenidos.

Para una VM con Nginx en el mismo host, configurar `KINORA_BIND_HOST=127.0.0.1`
y `KINORA_PUBLIC_HOST_ONLY=1`. Detrás de Cloudflare, configurar
`real_ip_header CF-Connecting-IP` en Nginx y limitar `set_real_ip_from` a los
rangos IPv4 e IPv6 oficiales. Nginx sobrescribe `X-Real-IP` con la dirección
validada del visitante. Una vez probado ese paso, activar
`KINORA_REQUIRE_TRUSTED_PROXY=1`. Python solo acepta al proxy local con una IP
válida y aplica el baneo antes de servir HTML, API o chat. Un fallo del
registro de baneos devuelve 503. La credencial operativa del servidor
conserva el acceso a las rutas administrativas para recuperar el servicio.

En el firewall de la VM, restringir el ingreso al Nginx público a Cloudflare
o usar Cloudflare Tunnel. Authenticated Origin Pulls con un certificado
propio de la zona permite autenticar las conexiones HTTPS de esa zona.
Verificar la conexión mediante Cloudflare antes de cerrar el acceso directo
al origin. Mantener el puerto de Python en loopback y el acceso SSH de
administración según la configuración de la VM.
[Restaurar la IP del visitante](https://developers.cloudflare.com/support/troubleshooting/restoring-visitor-ips/restoring-original-visitor-ips/).
[Proteger el origen](https://developers.cloudflare.com/fundamentals/security/protect-your-origin-server/).
[Identificar solicitudes de Workers](https://developers.cloudflare.com/ruleset-engine/rules-language/fields/reference/cf.worker.upstream_zone/).

Para que el servidor compruebe el baneo al abrir páginas, usar `Bypass cache`
para HTML y las rutas de API si existe una regla general de caché en Cloudflare.
Mantener la caché de recursos públicos versionados en `/assets/`. Purgar el
HTML que siga servido por la configuración anterior. En una prueba con una IP
de administración distinta a la de reproducción, verificar el 403 mientras
está baneada y que se recupera el acceso al quitar el baneo.
[Opciones de caché de Cloudflare](https://developers.cloudflare.com/cache/how-to/cache-rules/settings/).

En Cloudflare, una regla personalizada con acción **Block** puede rechazar
Workers externos antes de que la solicitud llegue a la VM.

```text
(http.host eq "kinora.com.co"
  and http.request.uri.path in {"/api/session/bootstrap" "/api/stream" "/api/prefetch" "/api/tv/play" "/api/hls" "/api/download"}
  and cf.worker.upstream_zone ne ""
  and cf.worker.upstream_zone ne "kinora.com.co")
```

La vista previa local en Docker habilita `KINORA_LOCAL_PREVIEW` en Compose.
Para el registro de acceso de Nginx, usar `$uri` sin la cadena de consulta en
lugar de `$request` en las rutas de medios y autenticación.

### Respuesta operativa

Los eventos `[media-security]` indican si se alcanzó el límite de títulos
distintos o si un permiso se presentó desde tres redes diferentes. Registran
identificadores derivados y omiten cookies, URLs y permisos completos.
`POST /api/admin/media/revoke` acepta un JSON con `{"prefix":"…"}` o
`{"user_id":"…"}`. Exige autorización de administrador y el origen HTTPS
de Kinora. El prefijo puede ser el del permiso o el identificador del log.
El siguiente acceso se rechaza y las transferencias largas revisan la
revocación durante el envío. «Cerrar sesión en todos lados» también revoca
los permisos asociados a la cuenta.

En Cloudflare, mantener las respuestas de medios fuera de la caché y aplicar
un límite aparte a `/api/stream`, `/api/tv/play` y `/api/prefetch`. Empezar
en observación si el plan lo admite. Identificar redes de hosting en el
borde con `ip.src.asnum` y bloquear el ASN durante un incidente. Aplicar
desafíos interactivos en la página de entrada. Excluir el proxy y las
descargas, porque el reproductor solicita segmentos y rangos en segundo
plano. Antes de bloquear HLS por ausencia de `Referer`, comprobar también
`Sec-Fetch-Site` para conservar la reproducción en clientes compatibles.
El límite de origen por cookie funciona con cualquier plan de Cloudflare.
En el edge, se puede empezar con 20 arranques por minuto por IP sobre
`/api/stream` y `/api/tv/play`, y añadir una regla por cookie si el plan lo
permite. Si Bot Management está contratado, combinar ASN de hosting con
`cf.bot_management.score lt 30` y excluir bots verificados. Mantener
la regla de Workers externos separada de la clasificación por ASN.
[Límites de Cloudflare](https://developers.cloudflare.com/waf/rate-limiting-rules/).
[Reglas por ASN](https://developers.cloudflare.com/waf/custom-rules/use-cases/update-rules-customers-partners/).
[Excepciones de Super Bot Fight Mode](https://developers.cloudflare.com/bots/troubleshooting/false-positives/).

Al publicar, purgar HTML y los archivos JS de TV de builds anteriores en la
caché del CDN. Si las fuentes se guardan en Git, mantener el repositorio privado.
Las copias que ya contienen enlaces requieren rotación en los proveedores que
la permitan. Probar primero en una instancia privada con pocos espectadores.
Las señales protegidas pasan por Python y su tráfico de salida usa la VM.

## Salud de proveedores

La búsqueda automática agrupa VidSRC, HnEmbed e Ythd porque llaman al mismo
resolver. Si la cadena incluye TwoEmbed y VidSRC, intenta la segunda alternativa
al agotar las fuentes prioritarias. AnimeFLV queda detrás de AnimeAV1 y Latanime. Tiene hasta 4 segundos
por búsqueda y abre su circuito por al menos 15 minutos tras dos fallos
transitorios consecutivos con la configuración predeterminada.

`GET /api/admin/provider-metrics` utiliza la autorización de administrador ya
configurada en Kinora. Devuelve victorias, fallos de validación, estado del
circuito y percentiles p50 y p95. Las latencias toman las últimas 256 muestras
por ámbito. Los contadores se reinician con Python. La respuesta usa
`Cache-Control: no-store` y omite URLs, títulos y datos de sesiones.

Las conexiones HTTPS comprueban los certificados por defecto.
`STREAM_TLS_INSECURE_HOSTS` admite hosts exactos en el cliente compartido y
desactiva las redirecciones automáticas para esas peticiones. Dejarlo vacío
mantiene activa toda la verificación.

## Validación y despliegue

`npm run check` incluye pruebas de caché, precargas, cancelación, variantes de
audio y salida al terminar la ventana de gracia. No hace carga sobre terceros.
`python scripts/stream_smoke.py` intenta validar una película, una serie y un
anime en español latino e inglés. GitHub Actions usa el secreto
`TMDB_API_KEY` del repositorio. Si no está configurado, el smoke se omite.
Los fallos de la prueba real se muestran como advertencias y las pruebas
locales del backend siguen siendo obligatorias.

Después de actualizar main, reiniciar el proceso Python mediante el mecanismo
de despliegue habitual. No requiere instalar dependencias ni migrar datos.
Comparar el arranque de los mismos títulos y la CPU con dos reproducciones;
las pruebas locales no establecen capacidad ni ahorro en producción.
