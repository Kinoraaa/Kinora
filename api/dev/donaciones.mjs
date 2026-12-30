/**
 * Copia las direcciones de donación de Kinora (`src/lib/donations.js`) y sus QR a la página.
 * Ejecutar tras cambiarlas: node api/dev/donaciones.mjs
 */
import { copyFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { DONATION_COINS } from '../../src/lib/donations.js';

const url = ruta => new URL(`../${ruta}`, import.meta.url);
mkdirSync(url('public/recursos/donaciones/'), { recursive: true });
const lineas = DONATION_COINS.map(({ id, symbol, network, address, qr }) => {
  copyFileSync(url(`../public${qr}`), url(`public/recursos/donaciones/${id}.png`));
  return `  ${JSON.stringify({ id, symbol, network, address })}`;
}).join(',\n');
writeFileSync(
  url('public/recursos/donaciones.js'),
  `/* Copia de src/lib/donations.js. No editar aquí: node api/dev/donaciones.mjs */\nexport const MONEDAS = [\n${lineas}\n];\n`
);
