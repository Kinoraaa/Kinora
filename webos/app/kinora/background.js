// Parte de Kinora en el service worker de la extensión. Se carga después de bg.js (TV Tools), del que usa
// tvLoad() y applyUserAgent().
'use strict';
importScripts('kinora/key.js', 'kinora/update.js');
(() => {
  const SITE = 'https://kinora.com.co/';
  const START = chrome.runtime.getURL('kinora/start.html');
  const HOME = { url: [{ schemes: ['https'], hostEquals: 'kinora.com.co' }] };

  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (message?.kinora === 'ready') {
      tvLoad().then(state => applyUserAgent(state.settings)).catch(error => console.warn('Kinora: user agent', error))
        .then(() => kinoraUpdate.pending()).catch(() => null)
        .then(update => {
          reply({ update });
          // Se busca con Kinora ya abriéndose: lo que haya se instala la próxima vez, sin retrasar el arranque.
          kinoraUpdate.check().catch(error => console.warn('Kinora: actualización', error));
        });
      return true;
    }
    if (message?.kinora === 'install') {
      kinoraUpdate.install().catch(() => false).then(ok => reply({ ok }));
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

  // Nada saca al televisor de Kinora, igual que en la app de Android: a pantalla completa no se vería en qué web se está.
  // page.js ya para lo que empieza en la propia página; esto es para los marcos de otros sitios y las redirecciones.
  async function stayHome({ tabId, frameId, url }) {
    if (frameId !== 0 || !/^https?:/.test(url) || url.startsWith(SITE)) return;
    const { hostname, pathname, search, hash } = new URL(url);
    let back = SITE;
    if (/^(www\.)?kinora\.com\.co$/.test(hostname)) back = SITE.slice(0, -1) + pathname + search + hash;
    else {
      const tab = await chrome.tabs.get(tabId);
      if (tab.url?.startsWith(SITE)) back = tab.url;
    }
    await chrome.tabs.update(tabId, { url: back });
  }
  const guard = details => { stayHome(details).catch(() => {}); };
  chrome.webNavigation.onBeforeNavigate.addListener(guard);
  chrome.webNavigation.onCommitted.addListener(guard);

  // Tampoco se abren ventanas: taparían Kinora entera. Un enlace propio sigue en la misma pantalla.
  chrome.webNavigation.onCreatedNavigationTarget.addListener(({ tabId, sourceTabId, sourceFrameId, url }) => {
    chrome.tabs.remove(tabId).catch(() => {});
    if (sourceFrameId === 0 && url.startsWith(SITE)) chrome.tabs.update(sourceTabId, { url }).catch(() => {});
  });
})();
