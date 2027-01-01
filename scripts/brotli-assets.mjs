import { readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { brotliCompress, constants } from 'node:zlib';

const compress = promisify(brotliCompress);
const MIN_BYTES = 1024;

/**
 * Deja al lado de cada JS y CSS una copia ya comprimida con Brotli (`main-XXXX.js.br`).
 * Se hace una vez al compilar, con la compresión máxima; `server.py` solo la entrega.
 */
export default function brotliAssets() {
  return {
    name: 'kinora-brotli-assets',
    apply: 'build',
    async writeBundle({ dir }) {
      const assets = join(dir, 'assets');
      // De uno en uno: la VM compila con muy poca memoria.
      for (const name of await readdir(assets)) {
        if (!/\.(?:js|css)$/.test(name)) continue;
        const raw = await readFile(join(assets, name));
        if (raw.length < MIN_BYTES) continue;
        const packed = await compress(raw, {
          params: {
            [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT,
            [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
            [constants.BROTLI_PARAM_SIZE_HINT]: raw.length
          }
        });
        if (packed.length < raw.length) await writeFile(join(assets, `${name}.br`), packed);
      }
    }
  };
}
