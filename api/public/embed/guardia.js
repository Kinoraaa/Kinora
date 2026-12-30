/**
 * Detecta si el iframe lleva `sandbox`. Solo sirve para explicarlo; no intenta saltarlo.
 * Script clásico a propósito: dentro de un `sandbox` los módulos no cargan.
 */
(function (raiz) {
  /** ¿El iframe (o uno que lo contiene) lleva `sandbox`? */
  function enSandbox(ventana) {
    if (ventana.self === ventana.top) return false;
    if (ventana.origin === 'null') return true;
    try {
      // En un iframe normal, asignarse su propio dominio no hace nada; con sandbox está prohibido.
      ventana.document.domain = ventana.document.domain;
    } catch (error) {
      return Boolean(error && error.name === 'SecurityError');
    }
    return false;
  }

  raiz.KinoraGuardia = { enSandbox: enSandbox };
})(typeof window === 'undefined' ? globalThis : window);
