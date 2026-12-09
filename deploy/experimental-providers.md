# Providers recibidos el 17 de noviembre de 2026

Se incorporan los módulos enviados sin sustituir el registro actual ni sus
optimizaciones de concurrencia, cancelación y comprobación de contenido.

| Provider | Uso preparado | Resultado de las pruebas públicas desde el entorno de desarrollo |
| --- | --- | --- |
| n1mwq | Películas ES, búsqueda en PelisForte | Sin coincidencia estricta en los dos títulos probados |
| cinejoy | Películas/episodios EN | Sin fuente en los dos títulos probados |
| yapgrid | EN, ES, FR, PT según el idioma solicitado | Extrae enlaces, pero no superan el probe de reproducción |
| candyshop | Canales en vivo por código CA1–CA6 | CA1 y CA2 no devolvieron manifiesto |

Películas probadas: TMDB 278 (The Shawshank Redemption) y 1547 (The Lost Boys).
No se usaron URLs firmadas antiguas. Estas pruebas no demuestran un fallo
universal y tampoco acreditan funcionamiento desde Oracle. No se comprobó
audio por escucha ni se confirmó reproducción en serie.

Los tres providers de catálogo están registrados pero fuera de las cadenas
activas por defecto. Para pruebas controladas, `STREAM_EXPERIMENTAL_PROVIDERS`
acepta una lista separada por comas de `n1mwq,cinejoy,yapgrid`; requiere reiniciar
Python. Vaciar la variable los vuelve a retirar. No habilitarlos en producción
hasta verificar manifiesto/segmentos, título/episodio, idioma y compatibilidad
con la allowlist del proxy desde Oracle. No se amplió la allowlist con dominios
sin reproducción confirmada.

CandyShop queda disponible como resolver de TV (`resolve_live`), sin introducir
canales sin señal en el catálogo visible ni incluirlo en cadenas TMDB. Requiere
verificar una señal fresca antes de conectarlo a la selección de TV de la app.

Adaptaciones: matching compartido estricto para N1MWQ y series deshabilitadas
en ese provider (su búsqueda original era de películas); idioma de YapGrid
propagado por contexto de cada trabajador, sin probar idiomas alternativos;
CineJoy solo EN porque su solicitud no selecciona audio; POST compartido con
cancelación y sin repetir fallos con un segundo cliente; metadatos de CineJoy
obtenidos una sola vez. CandyShop rechaza IDs numéricos TMDB y canales desconocidos.
