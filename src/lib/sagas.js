import titles from './sagaTitles.json';

// Marvel's viewing order. Series appear once, in the position of their first season.
// https://www.marvel.com/articles/movies/mcu-timeline-order-disney-plus
const MCU = [
  241388, 1771, 211387, 299537, 1726, 10138, 1724, 76535, 10195, 76122,
  24428, 119569, 76338, 68721, 253980, 100402, 118340, 283995, 232125,
  61889, 38472, 99861, 102899, 62126, 62127, 62285, 271110, 497698,
  284054, 315635, 67178, 284052, 284053, 363088, 299536, 299534, 84958,
  91363, 138505, 85271, 566525, 88396, 429617, 524434, 634649, 453395,
  88329, 92749, 505642, 122226, 92783, 92782, 616037, 114471, 894205,
  774752, 640146, 447365, 114472, 609681, 533535, 138501, 202555,
  822119, 986056, 617126, 198178, 1439930, 213375,
  // New releases with a provisional narrative position.
  969681, 1003596, 1003598
];

// Filtros comunes a todas las sagas. 'solo' y 'avengers' solo existen donde la
// saga define teamMovies; el resto aparece si hay títulos de ese formato.
export const SAGA_FILTERS = ['all', 'movie', 'tv', 'extra', 'solo', 'avengers'];
const TEAM_FILTERS = ['solo', 'avengers'];

// TMDB aporta los datos. Las listas de cada continuidad están en orden narrativo.
export const SAGAS = [
  {
    slug: 'la-biblia',
    cover: 615,
    accent: '#f5dfa3',
    // Solo adaptaciones fieles al texto bíblico: sin sátiras, sin La última tentación
    // de Cristo y sin las versiones que reescriben la historia (Noé, Éxodo, etc.).
    tracks: [
      { key: 'wholeBible', ids: [43899, 44931, 2703, 2701, 2712, 2405, 16366, 9837, 6844, 474392, 29993, 243881,
        1167307, 2734, 58430, 33201, 2700, 15005, 2447, 355547, 1092329, 85077, 19649, 45139, 2331, 24192, 30973,
        36362, 2428, 235260, 1181107, 1374686, 1380415, 615, 532652, 335778, 62287, 476968] },
      { key: 'oldTestament', ids: [2703, 2701, 2712, 2405, 16366, 9837, 6844, 474392, 29993, 243881, 1167307, 2734,
        58430, 33201, 2700, 15005] },
      { key: 'newTestament', ids: [2447, 355547, 1092329, 85077, 19649, 45139, 2331, 24192, 30973, 36362, 2428,
        235260, 1181107, 1374686, 1380415, 615, 532652, 335778, 62287, 476968] }
    ]
  },
  {
    slug: 'dune',
    cover: 438631,
    accent: '#ffd193',
    tracks: [
      { key: 'modern', ids: [90228, 438631, 693134, 1170608] },
      { key: 'lynch', ids: [841] },
      { key: 'miniseries', ids: [19566, 9156] }
    ],
    prequels: [90228]
  },
  {
    slug: 'terminator',
    cover: 280,
    accent: '#91d8ff',
    tracks: [
      { key: 'salvation', ids: [218, 280, 296, 534] },
      { key: 'sarah', ids: [218, 280, 433] },
      { key: 'darkFate', ids: [218, 280, 290859] },
      { key: 'genisys', ids: [87101] },
      { key: 'zero', ids: [239287] }
    ]
  },
  {
    slug: 'blade-runner',
    cover: 335984,
    accent: '#c0acff',
    tracks: [{ key: 'main', ids: [78, 475946, 84553, 473072, 475759, 335984, 171802] }],
    shorts: [475946, 473072, 475759]
  },
  {
    slug: 'avengers',
    cover: 299534,
    accent: '#f0adff',
    tracks: [{ key: 'main', ids: MCU }],
    teamMovies: [24428, 99861, 299536, 299534, 1003596, 1003598],
    shorts: [211387, 76535, 76122, 119569, 253980],
    specials: [894205, 774752, 1439930],
    provisional: [969681, 1003596, 1003598]
  },
  {
    slug: 'volver-al-futuro',
    cover: 105,
    accent: '#ffbc90',
    tracks: [{ key: 'main', ids: [105, 165, 196, 4745] }],
    extras: [4745]
  },
  {
    slug: 'harry-potter',
    cover: 671,
    accent: '#c5a5ff',
    tracks: [
      { key: 'wizardingFilms', ids: [259316, 338952, 338953, 671, 672, 673, 674, 675, 767, 12444, 12445] },
      { key: 'hboSeries', ids: [224377] }
    ],
    prequels: [259316, 338952, 338953]
  },
  {
    slug: 'hombres-de-negro',
    cover: 607,
    accent: '#a5e5ff',
    tracks: [
      { key: 'theatrical', ids: [607, 608, 41154, 479455] },
      { key: 'animatedSeries', ids: [1153] }
    ]
  },
  {
    slug: 'indiana-jones',
    cover: 85,
    accent: '#ffd18b',
    tracks: [{ key: 'main', ids: [661, 87, 85, 89, 217, 335977] }],
    prequels: [661, 87]
  },
  {
    slug: 'el-padrino',
    cover: 238,
    accent: '#f1cf9b',
    tracks: [{ key: 'main', ids: [238, 240, 242] }]
  },
  {
    slug: 'el-planeta-de-los-simios',
    cover: 281338,
    accent: '#ffcf9e',
    tracks: [
      { key: 'reboot', ids: [61791, 119450, 281338, 653346] },
      { key: 'original', ids: [871, 1685, 1687, 1688, 1705] },
      { key: 'burton', ids: [869] }
    ]
  },
  {
    slug: 'john-wick',
    cover: 603692,
    accent: '#a8c4ff',
    // The Continental ocurre en los 70; Ballerina, entre el 3 y el 4.
    tracks: [{ key: 'main', ids: [72710, 245891, 324552, 458156, 541671, 603692] }],
    prequels: [72710],
    extras: [541671]
  },
  {
    slug: 'jurassic-park',
    cover: 329,
    accent: '#b9f0a3',
    // Las series animadas transcurren durante y después de Jurassic World.
    tracks: [{ key: 'main', ids: [329, 330, 331, 135397, 93741, 351286, 237512, 507086, 1234821] }]
  },
  {
    slug: 'toy-story',
    cover: 862,
    accent: '#ffe08a',
    // Lightyear es la película que Andy ve en 1995: va antes de Toy Story.
    tracks: [{ key: 'main', ids: [718789, 862, 863, 10193, 301528, 1084244] }],
    extras: [718789]
  },
  {
    slug: 'kung-fu-panda',
    cover: 9502,
    accent: '#ffc27a',
    tracks: [{ key: 'main', ids: [9502, 39898, 49444, 140300, 1011985] }]
  },
  {
    slug: 'mision-imposible',
    cover: 353081,
    accent: '#ffa3a3',
    tracks: [{ key: 'main', ids: [954, 955, 956, 56292, 177677, 353081, 575264, 575265] }]
  },
  {
    slug: 'piratas-del-caribe',
    cover: 22,
    accent: '#ffd9a0',
    tracks: [{ key: 'main', ids: [22, 58, 285, 1865, 166426] }]
  },
  {
    slug: 'rapido-y-furioso',
    cover: 168259,
    accent: '#ffb38a',
    // Reto Tokio ocurre después de la 6; Hobbs y Shaw es un spin-off.
    tracks: [{ key: 'main', ids: [9799, 584, 13804, 51497, 82992, 9615, 168259, 337339, 384018, 385128, 385687, 755679] }],
    extras: [384018]
  },
  {
    slug: 'star-wars',
    cover: 11,
    accent: '#ffe27a',
    tracks: [
      // Toda la galaxia en orden de la historia: películas y series de acción real y animadas.
      { key: 'galaxy', ids: [114479, 1893, 1894, 12180, 4194, 1895, 105971, 348350, 92830, 83867, 60554, 330459,
        11, 1891, 1892, 82856, 115036, 202879, 114461, 1228710, 140607, 181808, 181812] },
      { key: 'skywalker', ids: [1893, 1894, 1895, 11, 1891, 1892, 140607, 181808, 181812] }
    ],
    prequels: [114479]
  },
  {
    slug: 'matrix',
    cover: 603,
    accent: '#9ff5b0',
    tracks: [{ key: 'main', ids: [603, 55931, 604, 605, 624860] }],
    extras: [55931]
  },
  {
    slug: 'x-men',
    cover: 127585,
    accent: '#ffd66e',
    tracks: [
      { key: 'xmenOriginal', ids: [2080, 36657, 36658, 36668, 76170, 127585, 263115] },
      { key: 'xmenFirstClass', ids: [49538, 127585, 246655, 320288, 340102] },
      { key: 'deadpool', ids: [293660, 383498, 533535] },
      { key: 'animatedSeries', ids: [138502] }
    ],
    prequels: [2080, 49538]
  },
  {
    slug: 'transformers',
    cover: 1858,
    accent: '#9cc8ff',
    // Transformers Uno ocurre en Cybertron; Bumblebee (1987) y El despertar de las bestias (1994) van antes de 2007.
    tracks: [{ key: 'main', ids: [698687, 424783, 667538, 1858, 8373, 38356, 91314, 335988] }],
    prequels: [698687, 424783, 667538]
  },
  {
    slug: 'las-cronicas-de-narnia',
    cover: 411,
    accent: '#ffd9a8',
    tracks: [{ key: 'main', ids: [411, 2454, 10140] }]
  },
  {
    slug: 'la-era-de-hielo',
    cover: 425,
    accent: '#a8e6ff',
    tracks: [{ key: 'main', ids: [425, 950, 8355, 57800, 278154, 774825, 1384758] }],
    extras: [774825]
  },
  {
    slug: 'una-pareja-explosiva',
    cover: 2109,
    accent: '#ffb88a',
    tracks: [{ key: 'main', ids: [2109, 5175, 5174] }]
  },
  {
    slug: 'que-paso-ayer',
    cover: 18785,
    accent: '#ffe29a',
    tracks: [{ key: 'main', ids: [18785, 45243, 109439] }]
  },
  {
    slug: 'shrek',
    cover: 808,
    accent: '#c4f08f',
    // El Gato con Botas conoce a Shrek en la 2: su primera película es una precuela.
    tracks: [{ key: 'main', ids: [417859, 808, 809, 810, 10192, 315162, 421892] }],
    prequels: [417859],
    extras: [315162]
  },
  {
    slug: 'mad-max',
    cover: 76341,
    accent: '#ffb27a',
    // Furiosa transcurre antes de Furia en el camino.
    tracks: [{ key: 'main', ids: [9659, 8810, 9355, 786892, 76341] }],
    prequels: [786892]
  },
  {
    slug: 'jumanji',
    cover: 353486,
    accent: '#b6eb9a',
    tracks: [{ key: 'main', ids: [8844, 353486, 512200, 1260649] }]
  },
  {
    slug: 'bourne',
    cover: 2503,
    accent: '#a9c7e8',
    // El legado Bourne ocurre en paralelo a El ultimátum, con otro agente.
    tracks: [{ key: 'main', ids: [2501, 2502, 2503, 49040, 324668] }],
    extras: [49040]
  },
  {
    slug: 'james-bond',
    cover: 36557,
    accent: '#e8d29a',
    // Nunca digas nunca jamás no es de EON, pero es Bond con Sean Connery.
    tracks: [{ key: 'main', ids: [646, 657, 658, 660, 667, 668, 681, 253, 682, 691, 698, 699, 700, 36670, 707, 708,
      709, 710, 714, 36643, 36669, 36557, 10764, 37724, 206647, 370172] }],
    extras: [36670]
  },
  {
    slug: 'star-trek',
    cover: 13475,
    accent: '#9fd4ff',
    tracks: [
      { key: 'originalCrew', ids: [152, 154, 157, 168, 172, 174] },
      { key: 'nextGeneration', ids: [193, 199, 200, 201] },
      { key: 'kelvin', ids: [13475, 54138, 188927] }
    ]
  },
  {
    slug: 'godzilla',
    cover: 124905,
    accent: '#a6f0c8',
    tracks: [
      // Monarch salta entre los años 50 y 2015: va tras Godzilla (2014).
      { key: 'monsterverse', ids: [293167, 124905, 202411, 373571, 399566, 823464] },
      { key: 'toho', ids: [1678, 940721] }
    ]
  },
  {
    slug: 'el-senor-de-los-anillos',
    cover: 120,
    accent: '#f0d59a',
    // Segunda Edad, la guerra de los Rohirrim (183 años antes), El Hobbit (60 años antes) y la trilogía.
    tracks: [{ key: 'main', ids: [84773, 839033, 49051, 57158, 122917, 120, 121, 122] }],
    prequels: [84773, 49051, 57158, 122917],
    extras: [839033]
  },
  {
    slug: 'crepusculo',
    cover: 8966,
    accent: '#d9c2ff',
    tracks: [{ key: 'main', ids: [8966, 18239, 24021, 50619, 50620] }]
  },
  {
    slug: 'avatar',
    cover: 19995,
    accent: '#8fe6ff',
    tracks: [{ key: 'main', ids: [19995, 76600, 83533] }]
  },
  {
    slug: 'los-juegos-del-hambre',
    cover: 70160,
    accent: '#ffb48f',
    // La balada (10.º Juegos) y Amanecer en la cosecha (50.º) van antes que Katniss.
    tracks: [{ key: 'main', ids: [695721, 1300968, 70160, 101299, 131631, 131634] }],
    prequels: [695721, 1300968]
  }
];

export function sagaImage(path, size) {
  return path ? `https://image.tmdb.org/t/p/${size}${path}` : '';
}

export function visibleSagaTitles(ids, parental) {
  return [...new Set(ids)].filter(id => !parental || !titles[id].restricted);
}

export function sagaEntries(saga, ids, locale, order) {
  const entries = ids.map(id => {
    const row = titles[id];
    return {
      id,
      media: row.media,
      kind: row.media,
      title: locale === 'es' ? row.titleEs : row.title,
      year: row.release.slice(0, 4),
      release: row.release,
      poster: sagaImage(row.poster, 'w342'),
      thumbnail: sagaImage(row.backdrop, 'w300') || sagaImage(row.poster, 'w92'),
      backdrop: sagaImage(row.backdrop, 'w1280'),
      format: saga.shorts?.includes(id) ? 'short' : saga.specials?.includes(id) ? 'special' : row.media,
      note: saga.prequels?.includes(id) ? 'prequel' : saga.extras?.includes(id) ? 'companion' : '',
      provisional: order === 'chronological' && saga.provisional?.includes(id)
    };
  });
  // Fechas sin confirmar van al final. Los empates conservan el orden editorial.
  if (order !== 'chronological') {
    entries.sort((a, b) => (a.release || '9999').localeCompare(b.release || '9999'));
  }
  return entries;
}

const formatFilter = item => (item.format === 'movie' || item.format === 'tv' ? item.format : 'extra');

export function filterSagaEntries(saga, entries, filter) {
  if (TEAM_FILTERS.includes(filter)) {
    if (!saga.teamMovies) return entries;
    const teamOnly = filter === 'avengers';
    return entries.filter(item => item.format === 'movie' && saga.teamMovies.includes(item.id) === teamOnly);
  }
  if (!SAGA_FILTERS.includes(filter) || filter === 'all') return entries;
  return entries.filter(item => formatFilter(item) === filter);
}

// Opciones de "Mostrar" con resultados para esta saga, en el orden de SAGA_FILTERS.
export function sagaFilterOptions(saga, entries) {
  return SAGA_FILTERS.filter(value => value !== 'all'
    && (TEAM_FILTERS.includes(value) ? Boolean(saga.teamMovies) : entries.some(item => formatFilter(item) === value)));
}

// Texto sin tildes ni mayúsculas para el buscador de sagas.
export function foldText(text) {
  return String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

// El buscador encuentra una saga por su nombre o por cualquiera de sus títulos
// («hobbit» lleva a El señor de los anillos).
export function sagaMatches(name, ids, query) {
  const words = foldText(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = foldText([name, ...ids.flatMap(id => [titles[id].title, titles[id].titleEs])].join(' '));
  return words.every(word => text.includes(word));
}

export function sagaCover(saga, visibleIds) {
  return titles[visibleIds.includes(saga.cover) ? saga.cover : visibleIds[0]];
}
