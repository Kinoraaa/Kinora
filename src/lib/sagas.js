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

export function sagaCover(saga, visibleIds) {
  return titles[visibleIds.includes(saga.cover) ? saga.cover : visibleIds[0]];
}
