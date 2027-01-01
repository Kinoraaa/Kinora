// Primera página de la app. Espera a que el navegador tenga el User-Agent de TV (en el primer arranque aún no lo
// tiene, y Kinora cargaría como en un PC) y abre la web. También es la pantalla de «sin conexión».
'use strict';
(() => {
  const HOME = 'https://kinora.com.co/';
  const TEXTS = {
    es: ['No pudimos abrir Kinora. Revisa la conexión del televisor.', 'Reintentar'],
    en: ['We could not open Kinora. Check the TV’s connection.', 'Try again'],
  };
  const asked = decodeURIComponent(location.hash.slice(1));
  const target = asked.startsWith(HOME) ? asked : HOME;
  const open = () => location.replace(target);

  addEventListener('keydown', event => {
    if (event.key !== 'Escape' && event.key !== 'BrowserBack') return;
    event.preventDefault();
    chrome.runtime.sendMessage({ kinora: 'exit' });
  });
  addEventListener('contextmenu', event => event.preventDefault());

  if (!new URLSearchParams(location.search).has('failed')) {
    const limit = new Promise(resolve => { setTimeout(resolve, 3000); });
    Promise.race([chrome.runtime.sendMessage({ kinora: 'ready' }).catch(() => {}), limit]).then(open);
    return;
  }

  const [text, action] = TEXTS[navigator.language.slice(0, 2)] || TEXTS.en;
  const button = document.querySelector('button');
  document.querySelector('p').textContent = text;
  button.textContent = action;
  button.addEventListener('click', open);
  document.querySelector('main').hidden = false;
  button.focus();
  // La red del televisor suele tardar unos segundos tras encenderlo: entra sola cuando vuelve.
  setInterval(() => {
    fetch(HOME, { method: 'HEAD', cache: 'no-store' }).then(open, () => {});
  }, 5000);
})();
