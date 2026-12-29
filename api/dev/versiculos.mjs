/**
 * Copia los versículos de Kinora (`src/lib/verses.js`) al iframe.
 * Ejecutar tras cambiar la lista: node api/dev/versiculos.mjs
 */
import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { BIBLE_VERSES } from '../../src/lib/verses.js';

const lineas = BIBLE_VERSES.map(({ ref, text }) => `  ${JSON.stringify({ ref, text })}`).join(',\n');
writeFileSync(
  fileURLToPath(new URL('../public/embed/versiculos.js', import.meta.url)),
  `/* Copia de src/lib/verses.js. No editar aquí: node api/dev/versiculos.mjs */\nself.KinoraVersiculos = [\n${lineas}\n];\n`
);
