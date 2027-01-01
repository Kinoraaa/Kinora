/**
 * Idioma de la página. El HTML está en español y cada frase es su propia clave en textos.js:
 * si cambias una frase en el HTML, cámbiala también allí (la prueba avisa si se te olvida).
 */
const COLUMNA = { en: 0, fr: 1, pt: 2, de: 3 };
const LANG = { pt: 'pt-BR' };
const ATRIBUTOS = ['placeholder', 'aria-label', 'title', 'alt'];
const limpio = texto => texto.replace(/\s+/g, ' ').trim();
const html = document.documentElement;
const huecos = [];
let actual = 'es';
let textos = null;
let turno = 0;

/** Traduce una frase escrita en español. */
export const t = frase => (actual === 'es' ? frase : textos?.[frase]?.[COLUMNA[actual]] ?? frase);
export const idiomaActual = () => actual;

function apuntar(original, poner) {
  if (/\p{L}/u.test(original)) huecos.push({ original, clave: limpio(original), poner });
}

function recorrer(nodo) {
  if (nodo.matches('script, style, svg, pre, code, iframe, #lengua')) return;
  for (const nombre of ATRIBUTOS) {
    if (nodo.hasAttribute(nombre)) apuntar(nodo.getAttribute(nombre), texto => nodo.setAttribute(nombre, texto));
  }
  const sueltos = [...nodo.childNodes].filter(hijo => hijo.nodeType === Node.TEXT_NODE && hijo.data.trim());
  // Frase con enlaces o código dentro: se traduce entera, para poder cambiar el orden.
  if (sueltos.length && !nodo.querySelector('svg, img, input, select')) {
    apuntar(nodo.innerHTML, texto => { nodo.innerHTML = texto; });
    return;
  }
  sueltos.forEach(hijo => apuntar(hijo.data, texto => { hijo.data = texto; }));
  [...nodo.children].forEach(recorrer);
}

export async function cambiarIdioma(idioma, { guardar = false } = {}) {
  const mio = ++turno;
  if (idioma in COLUMNA && !textos) {
    try {
      const { TEXTOS } = await import('./textos.js?v=5');
      textos = TEXTOS;
    } catch {
      idioma = actual; // sin red: se queda como estaba
    }
  }
  if (mio !== turno) return;
  actual = idioma in COLUMNA ? idioma : 'es';
  html.lang = LANG[actual] || actual;
  for (const { original, clave, poner } of huecos) poner(actual === 'es' ? original : textos[clave]?.[COLUMNA[actual]] ?? original);
  if (guardar) {
    try { localStorage.setItem('kinora-api-idioma', actual); } catch { /* sin permiso: vale para esta visita */ }
  }
  document.dispatchEvent(new CustomEvent('kinora:idioma'));
  html.classList.remove('traduciendo');
}

apuntar(document.title, texto => { document.title = texto; });
document.querySelectorAll('meta[name="description"], meta[property="og:title"], meta[property="og:description"]')
  .forEach(meta => apuntar(meta.content, texto => { meta.content = texto; }));
recorrer(document.body);
if (html.dataset.idioma && html.dataset.idioma !== 'es') cambiarIdioma(html.dataset.idioma);
