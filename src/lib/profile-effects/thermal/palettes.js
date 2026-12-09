export const thermalPalettes = [
  {
    id: 'infrared',
    base: '#080711',
    swatch: '#fa536c',
    glow: '#ffa23948',
    stops: [
      [0, '#09091b'], [.16, '#1b185f'], [.27, '#373ee2'], [.38, '#3994f6'],
      [.47, '#64bef9'], [.55, '#9d87e7'], [.63, '#d757b5'], [.70, '#f84470'],
      [.77, '#ff5139'], [.86, '#ff942b'], [.95, '#ffdb62'], [1, '#fff8ce'],
    ],
  },
  {
    id: 'glacier',
    base: '#05131b',
    swatch: '#5cead9',
    glow: '#65eeda48',
    stops: [
      [0, '#081127'], [.16, '#143875'], [.30, '#304fbc'], [.45, '#5e9aff'],
      [.58, '#38cfca'], [.75, '#72f6d8'], [.92, '#b7fff0'], [1, '#edfffe'],
    ],
  },
  {
    id: 'solar',
    base: '#1b0a09',
    swatch: '#ffb35c',
    glow: '#ffbf6148',
    stops: [
      [0, '#220915'], [.16, '#61163a'], [.30, '#9b2350'], [.45, '#db4943'],
      [.60, '#f67d36'], [.75, '#ffb65b'], [.92, '#ffe58f'], [1, '#fff7d0'],
    ],
  },
];

export const DEFAULT_THERMAL_PALETTE = thermalPalettes[0].id;
