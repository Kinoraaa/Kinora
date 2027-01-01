import { codigoIframe, idValido, rutaVideo } from './codigo.js?v=5';
import { contador } from './contador.js?v=5';
import { desplegable } from './desplegable.js?v=5';
import { t } from './idioma.js?v=5';

const BASE = 'https://api.kinora.com.co';
const $ = id => document.getElementById(id);
const form = $('ajustes');
const lista = $('resultados');
const buscar = $('buscar');
let ultima = $('vista').getAttribute('src');
let relojVista = 0;

// Matrix y Breaking Bad: lo que se ve antes de elegir nada.
const INICIAL = { pelicula: '603', serie: '1396' };
let escrito = false; // ID puesto a mano: cambiar de tipo no lo borra

function leer() {
  return {
    tipo: form.elements.tipo.value, id: $('id').value.trim(), temporada: $('temporada').value,
    episodio: $('episodio').value, idioma: $('idioma').value
  };
}

function actualizar() {
  const datos = leer();
  $('campo-temporada').hidden = datos.tipo !== 'serie';
  $('campo-episodio').hidden = datos.tipo !== 'serie';
  const nota = $('id-nota');
  const valido = idValido(datos.id);
  nota.classList.toggle('mal', !valido);
  nota.textContent = valido
    ? t(datos.tipo === 'serie' ? 'Número de TMDB (1396) o código de IMDb (tt0903747).' : 'Número de TMDB (603) o código de IMDb (tt0133093).')
    : t('Escribe solo el número de TMDB, o un código de IMDb que empiece por tt.');
  $('id').setAttribute('aria-invalid', String(!valido));
  if (!valido) return;
  const ruta = rutaVideo(datos);
  $('codigo').textContent = codigoIframe(BASE, ruta);
  clearTimeout(relojVista);
  relojVista = setTimeout(() => {
    if (ruta === ultima) return;
    ultima = ruta;
    // El marco redirige a kinora.com.co: ya es otro origen y solo se cambia la dirección.
    $('vista').src = ruta;
  }, 500);
}

function mostrar(abierta) {
  lista.hidden = !abierta;
  buscar.setAttribute('aria-expanded', String(abierta));
}

function elegir(titulo) {
  form.elements.tipo.value = titulo.tipo;
  $('id').value = titulo.id;
  escrito = false;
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
  detalle.textContent = [t(titulo.tipo === 'serie' ? 'Serie' : 'Película'), titulo.anio].filter(Boolean).join(' · ');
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
      if (respuesta.status === 429) nota(t('Vas muy rápido. Espera un minuto y vuelve a buscar.'));
      else if (!respuesta.ok) nota(t('La búsqueda no está disponible ahora. Puedes escribir el ID a mano.'));
      else if (!datos.resultados.length) nota(t('Sin resultados. Prueba con el título original.'));
      else { lista.replaceChildren(...datos.resultados.map(fila)); mostrar(true); }
    } catch (error) {
      if (error.name !== 'AbortError') nota(t('No hay conexión. Puedes escribir el ID a mano.'));
    }
  }, 350);
});
document.addEventListener('keydown', evento => { if (evento.key === 'Escape') mostrar(false); });
document.addEventListener('pointerdown', evento => { if (!evento.target.closest('.campo')?.contains(lista)) mostrar(false); });
desplegable($('idioma'));
contador($('temporada'));
contador($('episodio'));
form.addEventListener('submit', evento => evento.preventDefault());
form.addEventListener('input', ({ target }) => {
  if (target === buscar) return;
  if (target === $('id')) escrito = target.value.trim() !== '';
  if (target.name === 'tipo' && !escrito) {
    $('id').value = INICIAL[target.value];
    $('temporada').value = '';
    $('episodio').value = '';
    buscar.value = '';
    mostrar(false);
  }
  actualizar();
});
document.addEventListener('kinora:idioma', () => { mostrar(false); actualizar(); });
actualizar();
