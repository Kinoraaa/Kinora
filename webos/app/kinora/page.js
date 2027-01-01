// Dentro de la web de Kinora, antes que su propio código: lo que en Android TV hace MainActivity.java con el mando.
'use strict';
(() => {
  const EXIT_WAIT = 3000;
  const isBack = event => ['Escape', 'BrowserBack', 'GoBack'].includes(event.key) || event.keyCode === 461;

  // Si Cloudflare obligara a quitar el User-Agent de TV, el modo TV sigue puesto.
  try { localStorage.setItem('kinora:tv-mode', 'on'); } catch { /* sin almacenamiento */ }

  // Un anuncio no puede llevarse la pantalla a otra web: se cancela antes de salir y la película sigue donde estaba.
  window.navigation?.addEventListener('navigate', event => {
    const { origin, hostname } = new URL(event.destination.url);
    if (origin !== location.origin && hostname !== 'www.kinora.com.co' && event.cancelable) event.preventDefault();
  });

  const TEXT = {
    es: 'Pulsa «Atrás» otra vez para salir',
    en: 'Press Back again to exit',
  };
  let notice = null;
  let armed = 0;
  let timer = 0;
  function askExit() {
    if (Date.now() - armed < EXIT_WAIT) {
      document.dispatchEvent(new CustomEvent('kinora-webos-exit'));
      return;
    }
    armed = Date.now();
    if (!notice) {
      notice = document.createElement('div');
      notice.setAttribute('role', 'status');
      notice.style.cssText = 'position:fixed;left:50%;bottom:48px;transform:translateX(-50%);z-index:2147483647;'
        + 'padding:14px 28px;border-radius:14px;background:rgba(3,8,24,.94);color:#fff;font:600 20px/1.4 sans-serif;'
        + 'box-shadow:0 0 0 2px #2f5fe0;pointer-events:none';
    }
    const locale = (() => { try { return localStorage.getItem('kinora_ui_locale'); } catch { return null; } })();
    notice.textContent = TEXT[(locale || navigator.language).slice(0, 2)] || TEXT.en;
    (document.body || document.documentElement).append(notice);
    clearTimeout(timer);
    timer = setTimeout(() => notice.remove(), EXIT_WAIT);
  }

  // El mando manda «Atrás» como Escape. Muchos diálogos de Kinora se cierran con Escape sin marcarlo como usado, y el
  // navegador retrocedía además una página. Como «GoBack», igual que en Android, Kinora hace una sola cosa y dice si
  // la hizo; si no, está en el inicio y toca salir.
  addEventListener('keydown', event => {
    if (!event.isTrusted || !isBack(event)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.repeat) return;
    const unused = (document.activeElement || document.body || document.documentElement)
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'GoBack', bubbles: true, cancelable: true }));
    if (unused) askExit();
  }, true);

  // En la app de Android, Kinora enfoca los campos en solo lectura para que no salga el teclado al pasar por ellos. Aquí
  // ya lo evita el navegador, y con el campo así haría falta pulsar OK dos veces.
  addEventListener('focusin', ({ target }) => {
    if (!target.hasAttribute?.('data-tv-quiet')) return;
    target.removeAttribute('readonly');
    target.removeAttribute('data-tv-quiet');
  }, true);
})();
