// Primera página de la app. Espera a que el navegador tenga el User-Agent de TV (en el primer arranque aún no lo
// tiene, y Kinora cargaría como en un PC) y abre la web. También es la pantalla de «sin conexión».
'use strict';
(() => {
  const HOME = 'https://kinora.com.co/';
  const TEXTS = {
    es: ['No pudimos abrir Kinora. Revisa la conexión del televisor.', 'Reintentar',
      'Actualizando Kinora a la versión $1. Tarda unos minutos y la app se cierra al terminar: ábrela otra vez.', 'Abrir mientras tanto',
      'Hay una versión nueva de Kinora ($1). Para que se instale sola, añade Homebrew Channel a tu televisor.', 'Seguir'],
    en: ['We could not open Kinora. Check the TV’s connection.', 'Try again',
      'Updating Kinora to version $1. It takes a few minutes and the app closes when it is done: just open it again.', 'Open meanwhile',
      'A new version of Kinora is available ($1). To install updates automatically, add Homebrew Channel to your TV.', 'Continue'],
  };
  const words = TEXTS[navigator.language.slice(0, 2)] || TEXTS.en;
  const button = document.querySelector('button');
  const asked = decodeURIComponent(location.hash.slice(1));
  const target = asked.startsWith(HOME) ? asked : HOME;
  const open = () => location.replace(target);
  function show(text, action) {
    document.querySelector('p').textContent = text;
    button.textContent = action;
    document.querySelector('main').hidden = false;
    button.focus();
  }
  button.addEventListener('click', open);

  addEventListener('keydown', event => {
    if (event.key !== 'Escape' && event.key !== 'BrowserBack') return;
    event.preventDefault();
    chrome.runtime.sendMessage({ kinora: 'exit' });
  });
  addEventListener('contextmenu', event => event.preventDefault());

  if (!new URLSearchParams(location.search).has('failed')) {
    const limit = new Promise(resolve => { setTimeout(resolve, 3000); });
    Promise.race([chrome.runtime.sendMessage({ kinora: 'ready' }).catch(() => {}), limit]).then(async answer => {
      const version = answer?.update;
      if (!version) { open(); return; }
      show(words[2].replace('$1', version), words[3]);
      const { ok } = await chrome.runtime.sendMessage({ kinora: 'install' }).catch(() => ({}));
      if (!ok) show(words[4].replace('$1', version), words[5]);
      // Si la instalación se queda a medias, Kinora se abre igual.
      setTimeout(open, ok ? 300000 : 12000);
    });
    return;
  }

  show(words[0], words[1]);
  // La red del televisor suele tardar unos segundos tras encenderlo: entra sola cuando vuelve.
  setInterval(() => {
    fetch(HOME, { method: 'HEAD', cache: 'no-store' }).then(open, () => {});
  }, 5000);
})();
