import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import test from 'node:test';

const SRC = new URL('../src/', import.meta.url);
const strip = css => css.replace(/\/\*[\s\S]*?\*\//g, '');
const lite = strip(readFileSync(new URL('lite.css', SRC), 'utf8'));

test('la página ligera apaga todos los desenfoques de fondo', () => {
  const files = ['App.css', ...readdirSync(new URL('components/', SRC)).filter(f => f.endsWith('.css')).map(f => `components/${f}`)];
  const missing = [];
  for (const file of files) {
    for (const [, selector, body] of strip(readFileSync(new URL(file, SRC), 'utf8')).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!/(^|[\s;])backdrop-filter:\s*(?!none)/.test(body)) continue;
      for (const part of selector.split(',')) {
        // Basta con la última clase: `.stage__prompt .prompt-bar__field` → `.prompt-bar__field`.
        const name = part.trim().split(/\s+/).at(-1);
        const covered = lite.split(name).slice(1).some(rest => !/^[\w-]/.test(rest));
        if (!covered) missing.push(`${file}: ${part.trim()}`);
      }
    }
  }
  assert.deepEqual(missing, []);
});
