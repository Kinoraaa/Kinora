// Mundo aislado, solo en Kinora: pasa al service worker la orden de salir que da page.js.
document.addEventListener('kinora-webos-exit', () => chrome.runtime.sendMessage({ kinora: 'exit' }));
