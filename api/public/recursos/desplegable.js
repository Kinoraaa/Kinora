/** Convierte un <select> en el desplegable de Kinora (FilterSelect). El <select> sigue guardando el valor. Devuelve cómo repintarlo. */
const CARET = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
const TICK = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';
const simple = texto => texto.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');

export function desplegable(select, { icono = '' } = {}) {
  const etiqueta = select.labels[0];
  const caja = document.createElement('div');
  const boton = document.createElement('button');
  const menu = document.createElement('div');
  const valor = document.createElement('span');
  let escrito = { texto: '', hora: 0 };

  caja.className = 'selector';
  boton.className = 'selector__boton';
  boton.type = 'button';
  boton.id = `${select.id}-boton`;
  boton.setAttribute('aria-haspopup', 'listbox');
  boton.setAttribute('aria-expanded', 'false');
  boton.setAttribute('aria-controls', `${select.id}-menu`);
  valor.id = `${select.id}-valor`;
  boton.innerHTML = icono + CARET;
  boton.lastChild.before(valor);
  etiqueta.id ||= `${select.id}-etiqueta`;
  etiqueta.htmlFor = boton.id;
  boton.setAttribute('aria-labelledby', `${etiqueta.id} ${valor.id}`);
  menu.className = 'selector__menu';
  menu.id = `${select.id}-menu`;
  menu.hidden = true;
  menu.setAttribute('role', 'listbox');
  menu.setAttribute('aria-labelledby', etiqueta.id);

  const opciones = [...select.options].map(opcion => {
    const fila = document.createElement('button');
    fila.type = 'button';
    fila.tabIndex = -1;
    fila.setAttribute('role', 'option');
    fila.innerHTML = TICK;
    if (opcion.lang) fila.lang = opcion.lang;
    fila.prepend(opcion.text);
    fila.addEventListener('click', () => {
      select.value = opcion.value;
      pintar();
      abrir(false, true);
      select.dispatchEvent(new Event('input', { bubbles: true }));
    });
    return fila;
  });

  function pintar() {
    valor.textContent = select.selectedOptions[0].text;
    opciones.forEach((fila, i) => {
      fila.firstChild.data = select.options[i].text;
      fila.setAttribute('aria-selected', String(i === select.selectedIndex));
    });
  }

  function abrir(si, devolverFoco = false) {
    if (si) {
      const { top, bottom } = boton.getBoundingClientRect();
      const abajo = innerHeight - bottom;
      caja.classList.toggle('sube', abajo < 310 && top > abajo);
      escrito = { texto: '', hora: 0 };
    }
    menu.hidden = !si;
    caja.classList.toggle('abierto', si);
    boton.setAttribute('aria-expanded', String(si));
    if (si) opciones[select.selectedIndex].focus({ preventScroll: true });
    else if (devolverFoco) boton.focus({ preventScroll: true });
  }

  boton.addEventListener('click', () => abrir(menu.hidden));
  boton.addEventListener('keydown', evento => {
    if (evento.key === 'ArrowDown' || evento.key === 'ArrowUp') { evento.preventDefault(); abrir(true); }
  });
  menu.addEventListener('keydown', evento => {
    const i = opciones.indexOf(document.activeElement);
    let siguiente;
    if (evento.key === 'Tab') { abrir(false, true); return; }
    if (evento.key === 'Escape') { evento.preventDefault(); abrir(false, true); return; }
    if (evento.key === 'ArrowDown') siguiente = opciones[Math.min(i + 1, opciones.length - 1)];
    else if (evento.key === 'ArrowUp') siguiente = opciones[Math.max(0, i - 1)];
    else if (evento.key === 'Home') siguiente = opciones[0];
    else if (evento.key === 'End') siguiente = opciones.at(-1);
    else if (evento.key.length === 1 && evento.key !== ' ' && !evento.ctrlKey && !evento.metaKey && !evento.altKey) {
      const hora = Date.now();
      escrito = { texto: (hora - escrito.hora < 600 ? escrito.texto : '') + simple(evento.key), hora };
      siguiente = [...opciones.slice(i + 1), ...opciones.slice(0, i + 1)].find(fila => simple(fila.textContent).startsWith(escrito.texto));
    }
    if (siguiente) { evento.preventDefault(); siguiente.focus(); }
  });
  document.addEventListener('pointerdown', evento => { if (!menu.hidden && !caja.contains(evento.target)) abrir(false); });

  menu.append(...opciones);
  select.before(caja);
  caja.append(boton, menu, select);
  select.hidden = true;
  pintar();
  document.addEventListener('kinora:idioma', pintar);
  return pintar;
}
