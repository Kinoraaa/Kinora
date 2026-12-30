/** Flechas de Kinora para un <input type="number">, en lugar de las del navegador. Vacío = «el primero». */
const flecha = trazo => `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${trazo}"/></svg>`;

/** Valor siguiente: desde vacío sube a 1, y por debajo del mínimo vuelve a vacío. */
export function siguiente(valor, paso, min, max) {
  if (valor === '') return paso > 0 ? '1' : '';
  const numero = Number(valor) + paso;
  return numero < min ? '' : String(Math.min(numero, max));
}

export function contador(input) {
  const caja = document.createElement('div');
  const botones = document.createElement('div');
  caja.className = 'contador';
  botones.className = 'contador__flechas';
  // Con teclado y lector de pantalla se usan las flechas del propio campo.
  botones.setAttribute('aria-hidden', 'true');

  const mover = paso => {
    const nuevo = siguiente(input.value, paso, Number(input.min), Number(input.max));
    if (nuevo === input.value) return;
    input.value = nuevo;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  };

  for (const [paso, trazo] of [[1, 'm6 15 6-6 6 6'], [-1, 'm6 9 6 6 6-6']]) {
    const boton = document.createElement('button');
    let reloj = 0;
    const soltar = () => clearTimeout(reloj);
    const repetir = () => { mover(paso); reloj = setTimeout(repetir, 90); };
    boton.type = 'button';
    boton.tabIndex = -1;
    boton.innerHTML = flecha(trazo);
    boton.addEventListener('pointerdown', evento => {
      if (evento.button) return;
      evento.preventDefault();
      mover(paso);
      soltar();
      reloj = setTimeout(repetir, 420); // mantener pulsado sigue contando
    });
    for (const nombre of ['pointerup', 'pointerleave', 'pointercancel']) boton.addEventListener(nombre, soltar);
    botones.append(boton);
  }

  input.addEventListener('keydown', evento => {
    const paso = { ArrowUp: 1, ArrowDown: -1 }[evento.key];
    if (!paso) return;
    evento.preventDefault();
    mover(paso);
  });
  input.before(caja);
  caja.append(input, botones);
}
