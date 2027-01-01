# Kinora para televisores LG (webOS)

App nativa (`.ipk`) que abre Kinora a pantalla completa dentro de **Chromium 159**, no en el navegador del televisor. El
motor es el de [WebOS-Chromium](https://github.com/sarahahzub/WebOS-Chromium) (BSD de 3 cláusulas). Todo está en esta
carpeta: no cambia la web ni sus compilaciones.

## Compilar

Hace falta Python 3.9 o posterior, sin paquetes adicionales. Funciona en Windows, Linux y macOS, y tarda un minuto.

```bash
python webos/build.py
```

La primera vez descarga el paquete original (119 MB) a `webos/.cache/` y comprueba su sha256. El resultado queda en
`webos/dist/co.com.kinora.tv_<versión>_arm.ipk`. Git ignora las dos carpetas: GitHub no admite archivos de más de 100 MB,
así que el `.ipk` se publica como adjunto de una release.

- `--ipk RUTA`: usa un paquete original ya descargado.
- `--chromium-repo RUTA`: clon de WebOS-Chromium (por defecto, `../WebOS-Chromium` junto a este repositorio). Es opcional.
  El clon no trae binarios; sirve para comprobar que los scripts del paquete son los de su código fuente.

Con la misma versión de Python y zlib el `.ipk` sale idéntico byte a byte. Con otra puede variar la compresión, no el contenido.

## Instalar

El televisor necesita el modo desarrollador de LG (o root) y unos 200 MB libres, más lo que ocupe el perfil.

1. En el televisor, instala **Developer Mode** desde la tienda de LG, entra con una cuenta de desarrollador de LG y activa
   *Dev Mode Status* y *Key Server*.
2. En el PC, con [webOS Dev Manager](https://github.com/webosbrew/dev-manager-desktop), añade el televisor e instala el `.ipk`.
   O con las herramientas de LG: `ares-install -d <televisor> webos/dist/co.com.kinora.tv_1.0.0_arm.ipk`.
3. Abre **Kinora** en la lista de apps.

La sesión de desarrollador caduca y LG borra entonces las apps instaladas así: hay que renovarla desde Developer Mode.
Kinora y Chromium Browser pueden estar instalados a la vez, cada uno con sus datos.

## Actualizaciones

La web que abre la app es la de siempre, así que sus cambios llegan con cada despliegue. Para la app y su navegador:

1. `python desktop/publicar.py --webos 1.0.1 "Novedades"` compila, firma la ficha con la clave de las otras apps y deja en
   `desktop/build/subir/` el `.ipk` y `kinora-webos.json`. Se suben a R2 en ese orden.
2. Al abrirse, Kinora lee la ficha en segundo plano y comprueba la firma (`app/kinora/update.js`).
3. La próxima vez que se abre, pide a Homebrew Channel que la instale (`app/update.sh`) y lo dice en pantalla. El televisor
   cierra la app al terminar y hay que abrirla otra vez. La sesión se conserva.

LG no deja que una app se instale a sí misma: el televisor necesita
[Homebrew Channel](https://github.com/webosbrew/webos-homebrew-channel), que no pide root. Sin él, Kinora avisa de la versión
nueva y se instala a mano. Como mucho hay un intento al día por versión.

## Mando

| Tecla | Qué hace |
|---|---|
| Flechas, OK | La navegación del modo TV de Kinora. OK en un campo de texto abre el teclado de LG. |
| Atrás | Sale de pantalla completa, cierra diálogos o vuelve. En el inicio, dos veces seguidas cierra la app. |
| Reproducir, pausa, avanzar, retroceder | Controlan el reproductor de Kinora. |
| Puntero del Magic Remote | Funciona como ratón. |
| Botón rojo | Nada: en Chromium abría el menú contextual. |
| Volumen, inicio | Los atiende el televisor. |

Para iniciar sesión se muestra un QR que se abre con el celular, igual que en la app de Android TV.

## Compatibilidad

**Kinora para webOS todavía no se ha probado en ningún televisor.** Lo que sigue es lo que declara WebOS-Chromium sobre el motor.

| | Televisores |
|---|---|
| Declarado compatible | webOS 3.4 a 11 |
| Confirmado por usuarios, webOS 3 y 4 | 49UH650V y UH6500 (3.4.3), 55UJ675V (3.9), 49SK8000PVA (4.4.3), B9 (4.5), OLED65C97LA (4.10.2) |
| Confirmado por usuarios, webOS 5 | OLED48CX (5.5.0), OLED55CX9LA y OLED55GX6LA (5.6.2) |
| Confirmado por usuarios, webOS 6 o posterior | OLED55C1, 50UP7750PVB, 43NANO756PR, 43UQ7500PSF, 32LQ620BPSB, LQ630B6LA, C3, B4, C4, C5, 43UR7500PSC, 50NANO81A6A |
| Sin confirmar | El resto, incluido el **55UN71003LB con webOS 5.0** (el de pruebas de este proyecto) |
| No compatible | Anteriores a webOS 3.4 |

Cada confirmación es de la versión que había entonces, no siempre de la 1.2.37.

- **webOS 5 o posterior:** vídeo por hardware hasta 1080p a 60 fps.
- **webOS 3 y 4:** por hardware, solo H.264 hasta 1080p a 30 fps.
- **Sin DRM:** no hay Widevine.
- **Sin sandbox:** el núcleo del televisor no lo permite, y por eso Chromium corre con `--no-sandbox`. La app se limita a
  Kinora, pero la web incrusta contenido de terceros: conviene actualizar el motor cuando salga una versión nueva.

## Cómo funciona

No se recompila Chromium. `build.py` abre el paquete oficial fijado en `chromium.json`, deja intactos el navegador, sus
bibliotecas y el lanzador, y cambia esto:

| Parte | Cambio |
|---|---|
| `appinfo.json`, iconos | Identificador `co.com.kinora.tv`, nombre, logo y pantalla de arranque |
| `browser.flags` | `--kiosk`: pantalla completa sin interfaz, ni avisos, ni forma de salir de ella. Permisos negados sin preguntar |
| `bin/run.sh` | Abre siempre Kinora, le da el idioma del televisor y no guarda contraseñas |
| `ext/tvtools` | La extensión que trae el navegador, sin sus menús y con `app/kinora/` dentro |
| `en-US.pak` | En español los pocos textos de Chromium que pueden verse |

La extensión conserva su carpeta y su id porque el navegador los lleva fijos en el código. Sus partes:

- `start.html`, `start.js`: primera página. Espera a que esté puesto el User-Agent de TV y abre la web; también es la pantalla de «sin conexión».
- `page.js`: dentro de Kinora, traduce «Atrás» a la tecla `GoBack`, como hace la app de Android.
- `background.js`: cierre de la app, falta de conexión y que nada abra ventanas ni saque al televisor de Kinora.
- `update.js`: busca versiones nuevas. La clave pública (`key.js`) la pone `build.py` desde `desktop/clave-publica.xml`.
- `frames.js`: quita el menú contextual.

El User-Agent termina en ` KinoraTV/<versión> (webOS)`, que es como la web reconoce su app de TV (`src/lib/tvDevice.js`).

## Pruebas

```bash
python webos/tests/test_ipk.py          # el .ipk y el arranque, con un navegador de mentira

python webos/build.py --unpacked CARPETA_NUEVA
node webos/tests/browser.mjs RUTA_DE_CHROME CARPETA_NUEVA   # Node 22 o posterior
```

La segunda usa la web real y necesita [Chrome for Testing](https://googlechromelabs.github.io/chrome-for-testing/).

Solo en un televisor se puede comprobar:

- [ ] Arranca sin que se vea la interfaz del navegador, y vuelve a abrirse bien tras cerrarla y tras pulsar Inicio.
- [ ] Flechas, OK, Atrás, teclas multimedia y puntero.
- [ ] El teclado de LG al buscar.
- [ ] Vídeo con sonido, dentro de la página y a pantalla completa, y que «Atrás» salga de ella.
- [ ] Cambio de calidad, avance y TV en vivo durante más de 30 minutos.
- [ ] Inicio de sesión con QR, y que la sesión siga tras reiniciar el televisor.
- [ ] Actualización con Homebrew Channel (el resultado queda en `/tmp/co.com.kinora.tv/kinora-update.log`), y el aviso sin él.

Si algo falla, los registros están en `/tmp/co.com.kinora.tv/` (`browser.log`, `media.log`) y los de la sesión anterior, en
`data/lastlog.prev/` dentro de la carpeta de la app. Las opciones de diagnóstico de
[TESTING-FLAGS.md](https://github.com/sarahahzub/WebOS-Chromium/blob/main/TESTING-FLAGS.md) valen cambiando esa carpeta.
Por ejemplo, si la pantalla queda negra: `echo gpu=off >> /tmp/co.com.kinora.tv/media.opts` y abrir la app otra vez.

## Mantenimiento

- **Versión de Kinora:** la pone `desktop/publicar.py --webos` en `version.txt`.
- **Motor nuevo:** cambia `version`, `chromium`, `url` y `sha256` en `chromium.json` y compila. Si el original cambió en algo
  que se adapta, la compilación se detiene y dice dónde. La 1.2.37 es una versión de pruebas (*pre-release*); la tienda de
  webOS Homebrew ofrecía a 1 de enero de 2027 la 1.1.39, con Chromium 151.
- **Iconos:** `python webos/assets/make.py` (necesita Pillow) los regenera desde el logo.
- **Marca:** el nombre y el logo son de Kinora (ver `LICENSE`). Para distribuir la app hace falta su visto bueno.
