/**
 * Un anuncio de Adsterra en su propio documento: la red usa `atOptions` global y
 * `document.write`. Las claves son las mismas de `src/lib/ads.js` (formato iframe,
 * sin popups ni social bar). En local se pinta una muestra para no gastar impresiones.
 */
(function () {
  var FORMATOS = {
    '728x90': 'e7b8637fdc4443ce7481ae8f3e40f138',
    '468x60': '41f4b1cc732ff5d5b80d57b5a5dec216',
    '320x50': 'c56483621622a37e33986363fd3151ef'
  };
  var formato = new URLSearchParams(location.search).get('f');
  if (!Object.prototype.hasOwnProperty.call(FORMATOS, formato)) return;
  var medida = formato.split('x').map(Number);

  if (/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname)) {
    var muestra = document.createElement('div');
    muestra.setAttribute('data-muestra', '');
    muestra.textContent = 'Anuncio de muestra ' + formato;
    document.body.appendChild(muestra);
    return;
  }

  window.atOptions = { key: FORMATOS[formato], format: 'iframe', width: medida[0], height: medida[1], params: {} };
  document.write('<script src="https://bancadeltempoidea.org/22/' + FORMATOS[formato] + '"><\/script>');

  // La red no siempre respeta la medida pedida: se mide el anuncio real y se escala.
  function ajustar() {
    var nodo = document.querySelector('body iframe, body ins, body img');
    if (!nodo) return;
    nodo.style.transform = 'none';
    var caja = nodo.getBoundingClientRect();
    if (!caja.width || !caja.height) return;
    nodo.style.transform = 'scale(' + Math.min(1, innerWidth / caja.width, innerHeight / caja.height) + ')';
  }
  [800, 1600, 3000, 6000].forEach(function (ms) { setTimeout(ajustar, ms); });
  addEventListener('resize', ajustar);
})();
