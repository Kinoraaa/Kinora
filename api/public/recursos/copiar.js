document.addEventListener('click', async evento => {
  const boton = evento.target.closest('[data-copiar]');
  if (!boton) return;
  const original = boton.dataset.texto ??= boton.textContent;
  const origen = boton.dataset.copiar ? document.getElementById(boton.dataset.copiar) : boton.parentElement.querySelector('code');
  try {
    await navigator.clipboard.writeText(origen.textContent);
    boton.textContent = 'Copiado';
  } catch {
    // Sin permiso para el portapapeles: se deja el texto seleccionado.
    getSelection().selectAllChildren(origen);
    boton.textContent = 'Seleccionado';
  }
  boton.setAttribute('aria-live', 'polite');
  clearTimeout(boton._reloj);
  boton._reloj = setTimeout(() => { boton.textContent = original; }, 2000);
});
