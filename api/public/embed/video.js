(function () {
  const TEXTOS = {
    es: {
      pronto: 'Tráiler disponible pronto', reproducir: 'Reproducir', reintentar: 'Reintentar',
      sandbox: ['El iframe tiene el atributo sandbox', 'Si esta es tu página, bórralo del código del iframe. Si solo la visitas, avisa a quien la administra.'],
      titulo_no_encontrado: ['No encontramos este título', 'Revisa el ID en la dirección del iframe.'],
      temporada_no_encontrada: ['Esta temporada no existe', 'Revisa el número de temporada en la dirección del iframe.'],
      parametros_invalidos: ['La dirección del iframe no es correcta', 'Debe terminar en /embed/pelicula/ID o /embed/serie/ID.'],
      demasiadas_peticiones: ['Demasiadas consultas seguidas', 'Espera un minuto y pulsa Reintentar.'],
      sitio_bloqueado: ['El video no está disponible en este sitio', 'Escribe a contact@kinora.com.co si crees que es un error.'],
      otro: ['No pudimos cargar el video', 'Comprueba tu conexión o vuelve a intentarlo en unos minutos.']
    },
    en: { pronto: 'Trailer coming soon', reproducir: 'Play', reintentar: 'Try again' },
    pt: { pronto: 'Trailer em breve', reproducir: 'Reproduzir', reintentar: 'Tentar de novo' },
    fr: { pronto: 'Bande-annonce bientôt disponible', reproducir: 'Lire', reintentar: 'Réessayer' },
    de: { pronto: 'Trailer demnächst', reproducir: 'Abspielen', reintentar: 'Erneut versuchen' }
  };
  const $ = id => document.getElementById(id);
  const query = new URLSearchParams(location.search);
  const idioma = query.get('idioma') || 'es-MX';
  const t = Object.assign({}, TEXTOS.es, TEXTOS[idioma.slice(0, 2)]);
  document.documentElement.lang = TEXTOS[idioma.slice(0, 2)] ? idioma : 'es';
  document.querySelectorAll('[data-t]').forEach(nodo => { nodo.textContent = t[nodo.dataset.t]; });
  $('reintentar').addEventListener('click', () => location.reload());

  function estado(nombre) {
    $('marco').dataset.estado = nombre;
    $('marco').removeAttribute('aria-busy');
  }

  function avisar(codigo, enlace) {
    const [titulo, texto] = Array.isArray(t[codigo]) ? t[codigo] : t.otro;
    estado('aviso');
    $('aviso-titulo').textContent = titulo;
    $('aviso-texto').textContent = texto;
    $('aviso-codigo').textContent = enlace || '';
    $('aviso-codigo').hidden = !enlace;
    $('aviso').hidden = false;
  }

  function pedido() {
    const [tipo, id, temporada, sobra] = location.pathname.replace(/\/+$/, '').split('/').slice(2);
    if (!id || sobra !== undefined || (tipo === 'pelicula' && temporada !== undefined)) return null;
    const params = new URLSearchParams({ tipo, id, idioma });
    if (temporada !== undefined) params.set('temporada', temporada);
    try {
      if (window.self !== window.top && document.referrer) params.set('sitio', new URL(document.referrer).hostname);
    } catch { /* sin sitio conocido: cuenta como visita directa */ }
    return params;
  }

  /** Un versículo al azar que quepa entero en el marco; en uno muy bajo se puede desplazar. */
  function ponerVersiculo() {
    const lista = [...self.KinoraVersiculos];
    const caja = $('versiculo');
    do {
      const [{ text, ref }] = lista.splice(Math.floor(Math.random() * lista.length), 1);
      $('versiculo-texto').textContent = `“${text}”`;
      $('versiculo-cita').textContent = `— ${ref}`;
    } while (lista.length && caja.scrollHeight > caja.clientHeight + 1);
  }

  function reproducir() {
    $('portada').hidden = true;
    // El tráiler todavía no está activo: el hueco `#video` queda vacío.
    estado('pronto');
    $('pronto').hidden = false;
  }

  async function empezar() {
    if (KinoraGuardia.enSandbox(window)) { avisar('sandbox', 'api.kinora.com.co/docs/#sandbox'); return; }
    const params = pedido();
    if (!params) { avisar('parametros_invalidos'); return; }
    let datos;
    try {
      const respuesta = await fetch(`/api/video?${params}`, { signal: AbortSignal.timeout(15000) });
      datos = await respuesta.json();
      if (!respuesta.ok) { avisar(datos.error); return; }
    } catch { avisar('otro'); return; }

    document.title = datos.titulo;
    if (datos.imagen) {
      $('fondo').src = datos.imagen;
      $('fondo').hidden = false;
    }
    estado('listo');
    $('portada').hidden = false;
    ponerVersiculo();
    $('play').addEventListener('click', reproducir, { once: true });
  }
  empezar();
})();
