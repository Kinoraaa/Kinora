/* Va en <head>, sin defer: decide el idioma antes de pintar y evita el parpadeo en español. */
(function () {
  var html = document.documentElement;
  var idiomas = ['es', 'en', 'fr', 'pt', 'de'];
  var elegido = '';
  try { elegido = localStorage.getItem('kinora-api-idioma') || ''; } catch (error) { /* sin permiso: idioma del navegador */ }
  if (idiomas.indexOf(elegido) < 0) {
    elegido = (navigator.languages || [navigator.language || 'es']).map(function (codigo) {
      return String(codigo).slice(0, 2).toLowerCase();
    }).filter(function (codigo) { return idiomas.indexOf(codigo) >= 0; })[0] || 'es';
  }
  html.dataset.idioma = elegido;
  if (elegido === 'es') return;
  html.classList.add('traduciendo');
  // Si las traducciones no llegan, la página se ve igual, en español.
  setTimeout(function () { html.classList.remove('traduciendo'); }, 1500);
})();
