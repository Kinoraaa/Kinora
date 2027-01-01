/** Lo común a todas las páginas: idioma, barra de scroll de Kinora y pie. */
import { desplegable } from './desplegable.js?v=5';
import { cambiarIdioma, idiomaActual, t } from './idioma.js?v=5';

const GLOBO = '<svg class="globo" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.2"/><path d="M2.8 12h18.4M12 2.8c2.5 2.6 3.8 5.8 3.8 9.2s-1.3 6.6-3.8 9.2c-2.5-2.6-3.8-5.8-3.8-9.2S9.5 5.4 12 2.8z"/></svg>';
const lengua = document.getElementById('lengua');
lengua.value = idiomaActual();
const pintarLengua = desplegable(lengua, { icono: GLOBO });
lengua.addEventListener('input', () => cambiarIdioma(lengua.value, { guardar: true }));
document.addEventListener('kinora:idioma', () => {
  lengua.value = idiomaActual();
  pintarLengua();
});

// Barra flotante (OverlayScrollbar de Kinora). En pantallas táctiles no se pinta.
if (matchMedia('(hover: hover) and (pointer: fine)').matches) {
  const barra = document.createElement('div');
  const pulgar = document.createElement('span');
  barra.className = 'ovsb';
  barra.setAttribute('aria-hidden', 'true');
  pulgar.className = 'ovsb__thumb';
  barra.append(pulgar);
  document.body.append(barra);

  let cuadro = 0;
  let reloj = 0;
  let arrastra = false;
  const recorrido = () => document.documentElement.scrollHeight - innerHeight;
  const medir = () => {
    cuadro = 0;
    const total = recorrido();
    barra.hidden = total <= 8;
    if (barra.hidden) return;
    const alto = Math.max(36, (innerHeight / (total + innerHeight)) * innerHeight);
    pulgar.style.height = `${alto.toFixed(1)}px`;
    pulgar.style.transform = `translate3d(0, ${(4 + (scrollY / total) * (innerHeight - alto - 8)).toFixed(1)}px, 0)`;
  };
  const despertar = () => {
    cuadro ||= requestAnimationFrame(medir);
    if (arrastra) return;
    barra.classList.add('is-visible');
    clearTimeout(reloj);
    reloj = setTimeout(() => barra.classList.remove('is-visible'), 950);
  };
  const soltar = () => {
    if (!arrastra) return;
    arrastra = false;
    pulgar.classList.remove('is-dragging');
    despertar();
  };
  addEventListener('scroll', despertar, { passive: true });
  addEventListener('resize', despertar);
  pulgar.addEventListener('pointerdown', evento => {
    arrastra = true;
    clearTimeout(reloj);
    pulgar.classList.add('is-dragging');
    pulgar.setPointerCapture(evento.pointerId);
    evento.preventDefault();
  });
  pulgar.addEventListener('pointermove', evento => {
    if (!arrastra) return;
    const alto = pulgar.offsetHeight;
    const parte = Math.min(1, Math.max(0, (evento.clientY - 4 - alto / 2) / Math.max(1, innerHeight - alto - 8)));
    scrollTo({ top: parte * recorrido(), behavior: 'instant' });
  });
  pulgar.addEventListener('pointerup', soltar);
  pulgar.addEventListener('pointercancel', soltar);
  despertar();
}

// El año del pie es el de hoy. Traducir la frase la escribe de nuevo, así que se repite.
const ponerAnio = () => document.querySelectorAll('.anio').forEach(hueco => { hueco.textContent = new Date().getFullYear(); });
ponerAnio();
document.addEventListener('kinora:idioma', ponerAnio);

// Igual que en Kinora: el correo todavía no se guarda en ninguna parte.
document.querySelector('.foot__news')?.addEventListener('submit', evento => {
  evento.preventDefault();
  const boton = evento.target.querySelector('button');
  evento.target.reset();
  boton.textContent = t('Ya estás en la lista.');
  boton.classList.add('is-sent');
  evento.target.addEventListener('input', () => {
    boton.textContent = t('Avísame');
    boton.classList.remove('is-sent');
  }, { once: true });
});

let donar;
document.querySelector('[data-donar]')?.addEventListener('click', async () => {
  if (!donar) {
    const { MONEDAS } = await import('./donaciones.js?v=5');
    if (!donar) donar = panelDonar(MONEDAS);
  }
  if (!donar.open) donar.showModal();
});

// El panel se arma al abrirlo: con otro idioma se arma de nuevo.
document.addEventListener('kinora:idioma', () => { donar?.remove(); donar = undefined; });

function panelDonar(monedas) {
  const panel = document.createElement('dialog');
  panel.className = 'donate';
  panel.setAttribute('aria-labelledby', 'donate-title');
  panel.innerHTML = `<div class="donate__card">
    <header class="donate__head-row">
      <div class="donate__head"><span class="donate__eyebrow">${t('Apoya Kinora')}</span><h2 id="donate-title">${t('Donar en cripto')}</h2><p>${t('Tu aportación ayuda a mantener Kinora.')}</p></div>
      <button type="button" class="donate__close" aria-label="${t('Cerrar')}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </header>
    <div class="donate__grid">${monedas.map(({ id, symbol, network, address }) => `<article class="donate__coin">
      <div class="donate__coin-head"><span class="donate__symbol">${symbol}</span><span class="donate__network">${network}</span></div>
      <div class="donate__qr"><img src="/recursos/donaciones/${id}.png" alt="QR · ${symbol}" width="116" height="116"></div>
      <div class="donate__addr"><span>${t('Dirección de cadena')}</span><code id="donar-${id}">${address}</code></div>
      <button type="button" class="donate__copy" data-copiar="donar-${id}">${t('Copiar dirección')}</button>
    </article>`).join('')}</div>
    <p class="donate__note">${t('Envía solo en la red indicada. Una transferencia por otra red puede perderse y no se puede revertir.')}</p>
  </div>`;
  panel.addEventListener('click', evento => {
    if (evento.target === panel || evento.target.closest('.donate__close')) panel.close();
  });
  document.body.append(panel);
  return panel;
}
