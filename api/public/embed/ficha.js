(function () {
  const TEXTOS = {
    es: {
      trailer: 'Tráiler disponible pronto', reparto: 'Reparto', publicidad: 'Publicidad', reintentar: 'Reintentar',
      donde: 'Dónde ver', nadie: 'Sin plataformas registradas en este país.', creditos: 'Datos de TMDB, sin su aval ni certificación. Plataformas: JustWatch.',
      pelicula: 'Película', serie: 'Serie', temporada: 'Temporada', episodio: 'Episodio', temporadas: ['temporada', 'temporadas'],
      modos: { suscripcion: 'Suscripción', gratis: 'Gratis', alquiler: 'Alquiler', compra: 'Compra' },
      bloqueadorTitulo: 'Un bloqueador de anuncios está activo',
      bloqueadorTexto: 'Los anuncios mantienen gratis esta ficha. Permítelos en esta página y pulsa Reintentar. No abrimos ventanas emergentes.',
      sandboxTitulo: 'El iframe tiene el atributo sandbox',
      sandboxTexto: 'Con ese atributo la ficha no puede funcionar. Si esta es tu página, bórralo del código del iframe. Si solo la visitas, avisa a quien la administra.',
      fallos: {
        titulo_no_encontrado: ['No encontramos este título', 'Revisa el número de TMDB o el código de IMDb en la dirección del iframe.'],
        temporada_no_encontrada: ['Esta temporada no existe', 'Revisa el número de temporada en la dirección del iframe.'],
        episodio_no_encontrado: ['Este episodio no existe', 'Revisa el número de episodio en la dirección del iframe.'],
        parametros_invalidos: ['La dirección del iframe no es correcta', 'Debe terminar en /embed/pelicula/ID o /embed/serie/ID.'],
        demasiadas_peticiones: ['Demasiadas consultas seguidas', 'Espera un minuto y pulsa Reintentar.'],
        sitio_bloqueado: ['La ficha no está disponible en este sitio', 'Escribe a contact@kinora.com.co si crees que es un error.'],
        otro: ['No pudimos cargar la ficha', 'Comprueba tu conexión o vuelve a intentarlo en unos minutos.']
      }
    },
    en: {
      trailer: 'Trailer coming soon', reparto: 'Cast', publicidad: 'Advertisement', reintentar: 'Try again',
      donde: 'Where to watch', nadie: 'No services listed for this country.', creditos: 'Data from TMDB, not endorsed or certified by TMDB. Services: JustWatch.',
      pelicula: 'Movie', serie: 'Series', temporada: 'Season', episodio: 'Episode', temporadas: ['season', 'seasons'],
      modos: { suscripcion: 'Subscription', gratis: 'Free', alquiler: 'Rent', compra: 'Buy' }
    },
    pt: {
      trailer: 'Trailer em breve', reparto: 'Elenco', publicidad: 'Publicidade', reintentar: 'Tentar de novo',
      donde: 'Onde assistir', nadie: 'Nenhuma plataforma registrada neste país.', creditos: 'Dados do TMDB, sem seu aval ou certificação. Plataformas: JustWatch.',
      pelicula: 'Filme', serie: 'Série', temporada: 'Temporada', episodio: 'Episódio', temporadas: ['temporada', 'temporadas'],
      modos: { suscripcion: 'Assinatura', gratis: 'Grátis', alquiler: 'Aluguel', compra: 'Compra' }
    },
    fr: {
      trailer: 'Bande-annonce bientôt disponible', reparto: 'Distribution', publicidad: 'Publicité', reintentar: 'Réessayer',
      donde: 'Où regarder', nadie: 'Aucune plateforme répertoriée dans ce pays.', creditos: 'Données TMDB, sans approbation ni certification de TMDB. Plateformes : JustWatch.',
      pelicula: 'Film', serie: 'Série', temporada: 'Saison', episodio: 'Épisode', temporadas: ['saison', 'saisons'],
      modos: { suscripcion: 'Abonnement', gratis: 'Gratuit', alquiler: 'Location', compra: 'Achat' }
    },
    de: {
      trailer: 'Trailer demnächst', reparto: 'Besetzung', publicidad: 'Anzeige', reintentar: 'Erneut versuchen',
      donde: 'Wo ansehen', nadie: 'Keine Anbieter für dieses Land gefunden.', creditos: 'Daten von TMDB, nicht von TMDB unterstützt oder zertifiziert. Anbieter: JustWatch.',
      pelicula: 'Film', serie: 'Serie', temporada: 'Staffel', episodio: 'Folge', temporadas: ['Staffel', 'Staffeln'],
      modos: { suscripcion: 'Abo', gratis: 'Kostenlos', alquiler: 'Leihen', compra: 'Kaufen' }
    }
  };

  const $ = id => document.getElementById(id);
  const query = new URLSearchParams(location.search);
  const idioma = query.get('idioma') || 'es-MX';
  // Los avisos técnicos sin traducir salen en español.
  const t = Object.assign({}, TEXTOS.es, TEXTOS[idioma.slice(0, 2)]);
  const raiz = $('ficha');

  document.documentElement.lang = TEXTOS[idioma.slice(0, 2)] ? idioma : 'es';
  document.querySelectorAll('[data-t]').forEach(nodo => { nodo.textContent = t[nodo.dataset.t]; });
  document.querySelectorAll('[data-reintentar]').forEach(boton => boton.addEventListener('click', () => location.reload()));

  function pantalla(titulo, texto, codigo) {
    raiz.dataset.estado = 'fallo';
    raiz.removeAttribute('aria-busy');
    $('pantalla-titulo').textContent = titulo;
    $('pantalla-texto').textContent = texto;
    $('pantalla-codigo').textContent = codigo || '';
    $('pantalla-codigo').hidden = !codigo;
    $('pantalla').hidden = false;
  }
  const fallo = codigo => pantalla(...(t.fallos[codigo] || t.fallos.otro));

  function crear(etiqueta, texto) {
    const nodo = document.createElement(etiqueta);
    if (texto) nodo.textContent = texto;
    return nodo;
  }
  function foto(src, alt) {
    const img = crear('img');
    img.src = src;
    img.alt = alt || '';
    img.loading = 'lazy';
    return img;
  }

  function pedido() {
    const partes = location.pathname.replace(/\/+$/, '').split('/').slice(2);
    const [tipo, id, temporada, episodio, sobra] = partes;
    if (!id || sobra !== undefined || (tipo === 'pelicula' && temporada !== undefined)) return null;
    const params = new URLSearchParams({ tipo, id, idioma });
    if (temporada !== undefined) params.set('temporada', temporada);
    if (episodio !== undefined) params.set('episodio', episodio);
    if (query.get('pais')) params.set('pais', query.get('pais'));
    try {
      if (window.self !== window.top && document.referrer) params.set('sitio', new URL(document.referrer).hostname);
    } catch { /* sin sitio conocido: cuenta como visita directa */ }
    return params;
  }

  function pintar(d) {
    const { temporada, episodio } = d;
    const actual = episodio || temporada || d;
    document.title = `${d.titulo} · Kinora`;
    let ceja = t[d.tipo];
    if (temporada) ceja = `${t.temporada} ${temporada.numero}`;
    if (episodio) ceja += ` · ${t.episodio} ${episodio.numero}`;
    $('ceja').textContent = ceja;
    $('titulo').textContent = d.titulo;

    const meta = $('meta');
    const trozos = [];
    if (episodio?.nombre) trozos.push(episodio.nombre);
    if (actual.anio || d.anio) trozos.push(String(actual.anio || d.anio));
    const minutos = episodio ? episodio.duracion : temporada ? null : d.duracion;
    if (minutos) trozos.push(minutos >= 60 ? `${Math.floor(minutos / 60)} h ${minutos % 60} min` : `${minutos} min`);
    if (d.temporadas && !temporada) trozos.push(`${d.temporadas} ${t.temporadas[d.temporadas === 1 ? 0 : 1]}`);
    if (!episodio && d.generos.length) trozos.push(d.generos.join(', '));
    meta.textContent = trozos.join(' · ');
    if (d.nota) {
      if (trozos.length) meta.append(' · ');
      meta.append(crear('b', `★ ${d.nota.toLocaleString(idioma, { minimumFractionDigits: 1 })}`));
    }
    $('sinopsis').textContent = actual.sinopsis || d.sinopsis;

    const imagen = episodio?.imagen || d.fondo || temporada?.poster || d.poster;
    if (imagen) {
      $('escena-img').src = imagen;
      $('escena-img').hidden = false;
      $('fondo').style.backgroundImage = `url("${d.fondo || imagen}")`;
      $('fondo').classList.add('lista');
    }

    $('donde').hidden = false;
    let pais = d.donde.pais;
    try { pais = new Intl.DisplayNames([idioma], { type: 'region' }).of(pais); } catch { /* se queda el código */ }
    $('donde-titulo').textContent = `${t.donde} · ${pais}`;
    if (!d.donde.servicios.length) {
      const vacio = crear('li', t.nadie);
      vacio.className = 'vacio';
      $('servicios').append(vacio);
    }
    d.donde.servicios.forEach(servicio => {
      const fila = crear('li');
      const caja = d.donde.enlace ? crear('a') : crear('div');
      if (d.donde.enlace) Object.assign(caja, { href: d.donde.enlace, target: '_blank', rel: 'noopener noreferrer' });
      if (servicio.logo) caja.append(foto(servicio.logo));
      const nombre = crear('span', servicio.nombre);
      nombre.append(crear('small', t.modos[servicio.modo]));
      caja.append(nombre);
      fila.append(caja);
      $('servicios').append(fila);
    });

    if (d.reparto.length) {
      $('reparto').hidden = false;
      d.reparto.forEach(persona => {
        const fila = crear('li');
        fila.append(persona.foto ? foto(persona.foto) : crear('i', persona.nombre.slice(0, 1)), persona.nombre);
        if (persona.personaje) fila.append(crear('small', persona.personaje));
        $('reparto-lista').append(fila);
      });
    }
    raiz.dataset.estado = 'lista';
    raiz.removeAttribute('aria-busy');
  }

  /** Un solo anuncio, en una caja a su medida. Si la red no lo entrega, la caja se retira. */
  function anuncio() {
    const ancho = window.innerWidth;
    const [w, h] = ancho >= 790 ? [728, 90] : ancho >= 530 ? [468, 60] : [320, 50];
    // En un marco muy bajo el anuncio taparía la ficha.
    if (window.innerHeight < 320 || ancho < 300) return;
    const caja = $('anuncio');
    const marco = $('anuncio-marco');
    marco.width = w;
    marco.height = h;
    marco.src = `/espacio?f=${w}x${h}`;
    caja.classList.add('pendiente');
    caja.hidden = false;
    const inicio = Date.now();
    (function mirar() {
      let puesto = false;
      try {
        const nodo = marco.contentDocument.querySelector('body iframe, body ins, body img, body [data-muestra]');
        const medida = nodo && nodo.getBoundingClientRect();
        puesto = Boolean(medida && medida.width > 20 && medida.height > 10);
      } catch { puesto = false; }
      if (puesto) caja.classList.remove('pendiente');
      else if (Date.now() - inicio > 9000) { caja.hidden = true; marco.removeAttribute('src'); }
      else setTimeout(mirar, 600);
    })();
  }

  async function empezar() {
    if (KinoraGuardia.enSandbox(window)) {
      pantalla(t.sandboxTitulo, t.sandboxTexto, 'api.kinora.com.co/docs/#sandbox');
      return;
    }
    const params = pedido();
    if (!params) { fallo('parametros_invalidos'); return; }
    let datos;
    try {
      const respuesta = await fetch(`/api/ficha?${params}`, { signal: AbortSignal.timeout(15000) });
      datos = await respuesta.json();
      if (!respuesta.ok) { fallo(datos.error); return; }
    } catch { fallo('otro'); return; }
    pintar(datos);
    if (await KinoraGuardia.hayBloqueador(KinoraGuardia.pruebasDelNavegador(document))) {
      $('hueco').hidden = true;
      $('aviso-bloqueador').hidden = false;
      return;
    }
    anuncio();
  }
  empezar();
})();
