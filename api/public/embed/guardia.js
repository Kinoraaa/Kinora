/**
 * Avisos de la ficha: iframe con `sandbox` y bloqueador de anuncios.
 * Solo detecta y explica; nunca intenta saltarse ninguno de los dos.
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

  /**
   * Un bloqueador se da por seguro solo si, dos veces seguidas, el archivo de
   * control carga y el señuelo no (o queda oculto). Red caída, red lenta o un
   * anuncio sin relleno nunca cuentan.
   */
  async function hayBloqueador(pruebas) {
    async function ronda() {
      const [control, senuelo] = await Promise.all([pruebas.control(), pruebas.senuelo()]);
      if (control !== 'ok') return false;
      return senuelo === 'cortado' || Boolean(pruebas.oculto());
    }
    if (!(await ronda())) return false;
    await pruebas.esperar(900);
    return ronda();
  }

  /** 'ok' si respondió (aunque sea con error), 'cortado' si la petición no salió, 'lento' si no dio tiempo. */
  async function pedir(url, ms) {
    const corte = new AbortController();
    const reloj = setTimeout(function () { corte.abort(); }, ms || 5000);
    try {
      await fetch(url, { cache: 'no-store', credentials: 'omit', signal: corte.signal });
      return 'ok';
    } catch (error) {
      return corte.signal.aborted ? 'lento' : 'cortado';
    } finally {
      clearTimeout(reloj);
    }
  }

  function pruebasDelNavegador(documento) {
    const cebo = documento.createElement('div');
    cebo.className = 'AdBar ad_banner ads-banner sponsored-ad';
    cebo.setAttribute('aria-hidden', 'true');
    cebo.style.cssText = 'position:absolute;left:-9999px;top:0;width:300px;height:250px;pointer-events:none';
    cebo.textContent = '\u00a0';
    documento.body.appendChild(cebo);
    return {
      control: function () { return pedir('/embed/control.txt?' + Date.now()); },
      senuelo: function () { return pedir('/embed/ads?client=kinora&t=' + Date.now()); },
      oculto: function () {
        const estilo = getComputedStyle(cebo);
        return !cebo.isConnected || estilo.display === 'none' || estilo.visibility === 'hidden' || cebo.offsetHeight === 0;
      },
      esperar: function (ms) { return new Promise(function (listo) { setTimeout(listo, ms); }); }
    };
  }

  raiz.KinoraGuardia = { enSandbox: enSandbox, hayBloqueador: hayBloqueador, pruebasDelNavegador: pruebasDelNavegador };
})(typeof window === 'undefined' ? globalThis : window);
