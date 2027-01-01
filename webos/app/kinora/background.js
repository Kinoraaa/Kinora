// Parte de Kinora en el service worker de la extensión. Se carga después de bg.js (TV Tools), del que usa
// tvLoad() y applyUserAgent().
'use strict';
(() => {
  const START = chrome.runtime.getURL('kinora/start.html');
  const HOME = { url: [{ schemes: ['https'], hostEquals: 'kinora.com.co' }] };

  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (message?.kinora === 'ready') {
      tvLoad().then(state => applyUserAgent(state.settings)).catch(error => console.warn('Kinora: user agent', error))
        .then(() => reply(true));
      return true;
    }
    // Al cerrarse la última ventana, Chromium avisa al lanzador y este termina la app.
    if (message?.kinora === 'exit') {
      chrome.windows.getAll().then(all => all.forEach(one => chrome.windows.remove(one.id)));
    }
    return undefined;
  });

  // Si la primera página se abrió antes de que la extensión estuviera lista, es un error de Chromium: se abre otra vez.
  // El navegador del televisor la instala antes (parche 0083 de WebOS-Chromium); un Chrome de escritorio, no.
  async function rescueStart(tries) {
    for (const tab of await chrome.tabs.query({})) {
      if (!tab.url?.startsWith(START)) continue;
      if (tab.status === 'complete' && tab.title !== 'Kinora') chrome.tabs.update(tab.id, { url: tab.url });
      else if (tab.status === 'loading' && tries > 0) setTimeout(rescueStart, 500, tries - 1);
    }
  }
  rescueStart(10);

  // Sin conexión: la pantalla de Kinora en vez de la página de error de Chromium.
  chrome.webNavigation.onErrorOccurred.addListener(({ tabId, frameId, url, error }) => {
    if (frameId !== 0 || error === 'net::ERR_ABORTED') return;
    chrome.tabs.update(tabId, { url: `${START}?failed#${encodeURIComponent(url)}` });
  }, HOME);

  // Las ventanas que abren los marcos incrustados (publicidad) taparían Kinora entera. La app de Android tampoco las abre.
  chrome.webNavigation.onCreatedNavigationTarget.addListener(({ tabId, sourceFrameId }) => {
    if (sourceFrameId !== 0) chrome.tabs.remove(tabId).catch(() => {});
  });
})();
