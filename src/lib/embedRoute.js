import { streamLangFor } from './audioLangs';

const ID = /^(?:[1-9]\d{0,8}|tt\d{7,9})$/;
const SEASON = /^(?:0|[1-9]\d{0,2})$/;
const EPISODE = /^[1-9]\d{0,3}$/;
const IDIOMAS = ['es-MX', 'es-ES', 'en-US', 'pt-BR', 'fr-FR', 'de-DE'];

const ERRORES = {
  es: {
    parametros_invalidos: ['La dirección del embed no es correcta', 'Debe terminar en /embed/pelicula/ID o /embed/serie/ID.'],
    titulo_no_encontrado: ['No encontramos este título', 'Revisa el ID en la dirección del embed.'],
    temporada_no_encontrada: ['Esta temporada no existe', 'Revisa el número de temporada en la dirección del embed.'],
    episodio_no_encontrado: ['Este episodio no existe', 'Revisa el número de episodio en la dirección del embed.'],
    sandbox: ['El iframe tiene el atributo sandbox', 'Si esta es tu página, bórralo del código del iframe. Si solo la visitas, avisa a quien la administra.'],
    otro: ['No pudimos cargar el video', 'Comprueba tu conexión o vuelve a intentarlo en unos minutos.']
  },
  en: {
    parametros_invalidos: ['The embed address is not correct', 'It must end in /embed/pelicula/ID or /embed/serie/ID.'],
    titulo_no_encontrado: ['We could not find this title', 'Check the ID in the embed address.'],
    temporada_no_encontrada: ['This season does not exist', 'Check the season number in the embed address.'],
    episodio_no_encontrado: ['This episode does not exist', 'Check the episode number in the embed address.'],
    sandbox: ['The iframe has the sandbox attribute', 'If this is your page, remove it from the iframe code. If you are only visiting, tell the site administrator.'],
    otro: ['We could not load the video', 'Check your connection or try again in a few minutes.']
  },
  pt: {
    parametros_invalidos: ['O endereço do embed não está correto', 'Ele deve terminar em /embed/pelicula/ID ou /embed/serie/ID.'],
    titulo_no_encontrado: ['Não encontramos este título', 'Confira o ID no endereço do embed.'],
    temporada_no_encontrada: ['Esta temporada não existe', 'Confira o número da temporada no endereço do embed.'],
    episodio_no_encontrado: ['Este episódio não existe', 'Confira o número do episódio no endereço do embed.'],
    sandbox: ['O iframe tem o atributo sandbox', 'Se esta for sua página, remova-o do código do iframe. Se estiver apenas visitando, avise quem a administra.'],
    otro: ['Não foi possível carregar o vídeo', 'Verifique sua conexão ou tente novamente em alguns minutos.']
  },
  fr: {
    parametros_invalidos: ['L’adresse de l’embed n’est pas correcte', 'Elle doit finir par /embed/pelicula/ID ou /embed/serie/ID.'],
    titulo_no_encontrado: ['Nous n’avons pas trouvé ce titre', 'Vérifiez l’ID dans l’adresse de l’embed.'],
    temporada_no_encontrada: ['Cette saison n’existe pas', 'Vérifiez le numéro de saison dans l’adresse de l’embed.'],
    episodio_no_encontrado: ['Cet épisode n’existe pas', 'Vérifiez le numéro d’épisode dans l’adresse de l’embed.'],
    sandbox: ['L’iframe possède l’attribut sandbox', 'Si cette page est la vôtre, retirez-le du code de l’iframe. Si vous ne faites que visiter, prévenez son administrateur.'],
    otro: ['Impossible de charger la vidéo', 'Vérifiez votre connexion ou réessayez dans quelques minutes.']
  },
  de: {
    parametros_invalidos: ['Die Embed-Adresse ist nicht korrekt', 'Sie muss auf /embed/pelicula/ID oder /embed/serie/ID enden.'],
    titulo_no_encontrado: ['Diesen Titel haben wir nicht gefunden', 'Prüfe die ID in der Embed-Adresse.'],
    temporada_no_encontrada: ['Diese Staffel existiert nicht', 'Prüfe die Staffelnummer in der Embed-Adresse.'],
    episodio_no_encontrado: ['Diese Folge existiert nicht', 'Prüfe die Folgennummer in der Embed-Adresse.'],
    sandbox: ['Das iframe hat das Attribut sandbox', 'Wenn dies deine Seite ist, entferne es aus dem iframe-Code. Wenn du nur zu Besuch bist, informiere die Verwaltung.'],
    otro: ['Das Video konnte nicht geladen werden', 'Prüfe deine Verbindung oder versuche es in einigen Minuten erneut.']
  }
};

/** Textos de aviso del embed en el idioma de la interfaz. */
export function embedText(locale, codigo) {
  const idioma = String(locale || 'es').toLowerCase().replace('_', '-').split('-')[0];
  const tabla = ERRORES[idioma] || ERRORES.es;
  return tabla[codigo] || tabla.otro;
}

/**
 * Lee una dirección /embed/pelicula/ID o /embed/serie/ID[/temporada[/episodio]].
 * Acepta temporada y episodio también como parámetros de la consulta.
 */
export function parseEmbedPath(pathname, search = '') {
  const partes = String(pathname || '').split('/').filter(Boolean);
  if (partes[0] !== 'embed' || partes.length < 3) return null;
  const tipo = partes[1];
  if (tipo !== 'pelicula' && tipo !== 'serie') return null;
  const id = partes[2];
  if (!ID.test(id)) return null;
  if (tipo === 'pelicula' && partes.length > 3) return null;
  if (partes.length > 5) return null;

  const params = new URLSearchParams(search || '');
  const temporadaRaw = partes[3] ?? params.get('temporada');
  const episodioRaw = partes[4] ?? params.get('episodio');
  if (tipo === 'pelicula' && (temporadaRaw !== null || episodioRaw !== null)) return null;

  let season = null;
  let episode = null;
  if (tipo === 'serie') {
    if (temporadaRaw !== null && !SEASON.test(String(temporadaRaw))) return null;
    if (episodioRaw !== null && !EPISODE.test(String(episodioRaw))) return null;
    if (episodioRaw !== null && temporadaRaw === null) return null;
    if (temporadaRaw !== null) season = Number(temporadaRaw);
    if (episodioRaw !== null) episode = Number(episodioRaw);
  }

  const idiomaRaw = params.get('idioma');
  const idioma = IDIOMAS.includes(idiomaRaw) ? idiomaRaw : 'es-MX';
  return {
    tipo,
    id,
    media: tipo === 'serie' ? 'tv' : 'movie',
    isSeries: tipo === 'serie',
    season,
    episode,
    idioma,
    audioLang: streamLangFor(idioma)
  };
}
