import { altoValido, codigoIframe, idValido, rutaFicha } from './codigo.js';

const BASE = 'https://api.kinora.com.co';
const $ = id => document.getElementById(id);
const form = $('ajustes');
const lista = $('resultados');
const buscar = $('buscar');
let ultima = $('vista').getAttribute('src');
let relojVista = 0;

function leer() {
  return {
    tipo: form.elements.tipo.value, id: $('id').value.trim(), temporada: $('temporada').value,
    episodio: $('episodio').value, idioma: $('idioma').value, pais: $('pais').value
  };
}

function actualizar() {
  const datos = leer();
  $('serie').hidden = datos.tipo !== 'serie';
  $('episodio').disabled = !datos.temporada;
  const nota = $('id-nota');
  const valido = idValido(datos.id);
  nota.classList.toggle('mal', !valido);
  nota.textContent = valido
    ? 'Número de TMDB (45745) o código de IMDb (tt1727587).'
    : 'Escribe solo el número de TMDB, o un código de IMDb que empiece por tt.';
  $('id').setAttribute('aria-invalid', String(!valido));
  if (!valido) return;
  const ruta = rutaFicha(datos);
  $('codigo').textContent = codigoIframe(BASE, ruta, $('alto').value);
  clearTimeout(relojVista);
  relojVista = setTimeout(() => {
    $('vista').style.height = `${altoValido($('alto').value)}px`;
    if (ruta === ultima) return;
    ultima = ruta;
    // Se reemplaza la dirección sin sumar pasos al botón «atrás».
    $('vista').contentWindow.location.replace(ruta);
  }, 500);
}

function mostrar(abierta) {
  lista.hidden = !abierta;
  buscar.setAttribute('aria-expanded', String(abierta));
}

function elegir(titulo) {
  form.elements.tipo.value = titulo.tipo;
  $('id').value = titulo.id;
  $('temporada').value = '';
  $('episodio').value = '';
  buscar.value = titulo.titulo;
  mostrar(false);
  actualizar();
}

function fila(titulo) {
  const li = document.createElement('li');
  const boton = document.createElement('button');
  boton.type = 'button';
  const imagen = document.createElement(titulo.poster ? 'img' : 'i');
  if (titulo.poster) Object.assign(imagen, { src: titulo.poster, alt: '' });
  const texto = document.createElement('span');
  const nombre = document.createElement('b');
  nombre.textContent = titulo.titulo;
  const detalle = document.createElement('small');
  detalle.textContent = [titulo.tipo === 'serie' ? 'Serie' : 'Película', titulo.anio].filter(Boolean).join(' · ');
  texto.append(nombre, detalle);
  boton.append(imagen, texto);
  boton.addEventListener('click', () => elegir(titulo));
  li.append(boton);
  return li;
}

function nota(texto) {
  const li = document.createElement('li');
  li.className = 'nota';
  li.textContent = texto;
  lista.replaceChildren(li);
  mostrar(true);
}

let relojBusqueda = 0;
let corte;
buscar.addEventListener('input', () => {
  clearTimeout(relojBusqueda);
  corte?.abort();
  const q = buscar.value.trim();
  if (q.length < 2) { mostrar(false); return; }
  relojBusqueda = setTimeout(async () => {
    corte = new AbortController();
    const { signal } = corte;
    try {
      const respuesta = await fetch(`/api/buscar?${new URLSearchParams({ q, idioma: $('idioma').value })}`, { signal });
      const datos = await respuesta.json();
      if (signal.aborted) return;
      if (respuesta.status === 429) nota('Vas muy rápido. Espera un minuto y vuelve a buscar.');
      else if (!respuesta.ok) nota('La búsqueda no está disponible ahora. Puedes escribir el ID a mano.');
      else if (!datos.resultados.length) nota('Sin resultados. Prueba con el título original.');
      else { lista.replaceChildren(...datos.resultados.map(fila)); mostrar(true); }
    } catch (error) {
      if (error.name !== 'AbortError') nota('No hay conexión. Puedes escribir el ID a mano.');
    }
  }, 350);
});
document.addEventListener('keydown', evento => { if (evento.key === 'Escape') mostrar(false); });
document.addEventListener('pointerdown', evento => { if (!evento.target.closest('.campo')?.contains(lista)) mostrar(false); });
form.addEventListener('submit', evento => evento.preventDefault());
form.addEventListener('input', evento => { if (evento.target !== buscar) actualizar(); });
actualizar();
