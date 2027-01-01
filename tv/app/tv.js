// Lo que la app de TV le da a la página, antes de cargar la web. Aquí se imita la ventana de
// Windows para que las dos apps usen el mismo desktop/app/bridge.js, que va justo después.
(() => {
  if (window !== window.top || location.origin !== '__HOME__' || !window.kinoraHost) return;
  const host = window.kinoraHost;
  const waiting = new Map();
  const listeners = new Set();
  let last = 0;

  host.onmessage = event => {
    const data = JSON.parse(event.data);
    waiting.get(data.id)?.(data);
    waiting.delete(data.id);
  };
  const send = data => host.postMessage(JSON.stringify(data));
  const announce = (type, detail) => window.dispatchEvent(new CustomEvent(type, { detail }));

  // Navegadores de TV sin actualizar (antes de Chrome 103 y 116).
  AbortSignal.timeout ??= time => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException('Timeout', 'TimeoutError')), time);
    return controller.signal;
  };
  AbortSignal.any ??= signals => {
    const controller = new AbortController();
    signals.forEach(signal => {
      if (signal.aborted) controller.abort(signal.reason);
      else signal.addEventListener('abort', () => controller.abort(signal.reason), { once: true });
    });
    return controller.signal;
  };

  window.chrome ??= {};
  window.chrome.webview = {
    addEventListener: (_type, listener) => listeners.add(listener),
    postMessage(data) {
      // En una TV no hay otro navegador que abrir: la página enseña un QR para el celular.
      if (data.type === 'sign-in') {
        announce('kinora:tv-signin', {
          request: data.request, code: data.code,
          reply: ok => listeners.forEach(listener => listener({ data: { id: data.id, ok } })),
          cancel: () => listeners.forEach(listener => listener({ data: { cancel: true } })),
        });
      } else if (data.type === 'focus') announce('kinora:tv-signin-done');
    },
  };

  Object.defineProperty(window, 'kinoraTv', {
    value: Object.freeze({
      version: '__VERSION__',
      press: key => send({ type: 'press', key }),
      search: onTime => send({ type: 'search', onTime }),
      status: () => new Promise(resolve => {
        waiting.set(++last, resolve);
        send({ type: 'status', id: last });
      }),
    }),
  });

  // Todas las TV se ven como una pantalla de 1280 de ancho, tengan la densidad que tengan. Menos Fire TV:
  // su navegador encoge dos veces el video si la página no mide lo que la pantalla (ver index.html).
  const width = /\bAFT[A-Z0-9]+\b/.test(navigator.userAgent) ? 'device-width' : '1280';
  const fit = () => {
    const meta = document.querySelector('meta[name="viewport"]');
    if (meta) meta.content = `width=${width}`;
    return Boolean(meta);
  };
  if (!fit()) {
    const observer = new MutationObserver(() => { if (fit()) observer.disconnect(); });
    observer.observe(document, { childList: true, subtree: true });
  }
})();
