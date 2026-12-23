import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import postcss from 'postcss';
import oldTvCss, { oldSelectors, plainColors } from '../scripts/old-tv-css.mjs';

const read = path => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');
const convert = css => postcss([oldTvCss()]).process(css, { from: undefined }).root;

/** Lo que aplica un navegador viejo: { selector: { prop: valor } } de los bloques añadidos. */
function oldRules(css) {
  const out = {};
  convert(css).walkAtRules('supports', block => {
    assert.match(block.params, /^not /);
    block.walkRules(rule => rule.selectors.forEach(name => {
      out[name] ??= {};
      rule.walkDecls(({ prop, value }) => { out[name][prop] = value; });
    }));
  });
  return out;
}

test('los selectores modernos se traducen y :has() se omite', () => {
  assert.deepEqual(oldSelectors('.lite :is(.a, .b):hover'), ['.lite .a:hover', '.lite .b:hover']);
  assert.deepEqual(oldSelectors('.a:is(button)'), ['button.a']);
  assert.deepEqual(oldSelectors('.a:focus-visible'), ['.a:focus']);
  assert.deepEqual(oldSelectors('.a:has(> .b)'), []);
});

test('color-mix se queda con el color que más pesa', () => {
  assert.equal(plainColors('color-mix(in srgb, #111 80%, white)'), '#111');
  assert.equal(plainColors('1px solid color-mix(in srgb, #111 10%, #eee)'), '1px solid #eee');
});

test('la separación en flex pasa a márgenes y en grid no se toca', () => {
  assert.equal(oldRules('.a{display:flex;gap:8px}')['.a > * + :not(._)']['margin-inline-start'], '8px');
  assert.equal(oldRules('.a{display:flex;flex-direction:column;gap:8px}')['.a > * + :not(._)']['margin-top'], '8px');
  assert.deepEqual(oldRules('.a{display:grid;gap:8px}'), {});
});

test('una columna que pasa a fila o a grid pierde el margen de la columna', () => {
  const row = oldRules('.f{display:flex;flex-direction:column;gap:8px}.bar .f{flex-direction:row}');
  assert.equal(row['.bar .f > * + :not(._)']['margin-top'], '0');
  assert.equal(row['.bar .f > * + :not(._)']['margin-inline-start'], '8px');
  const grid = oldRules('.f{display:flex;flex-direction:column;gap:8px}.f.f--row{display:grid}');
  assert.equal(grid['.f.f--row > * + :not(._)']['margin-top'], '0');
});

test('los iconos ::before conservan su separación salvo si van flotando', () => {
  const css = '.a{display:inline-flex;gap:6px}.a::before{content:""}';
  assert.equal(oldRules(css)['.a::before']['margin-inline-end'], '6px');
  assert.equal(oldRules(`${css}.a::before{position:absolute}`)['.a::before'], undefined);
});

test('lo añadido solo lo leen navegadores viejos', () => {
  const root = convert('.a{display:flex;gap:8px;inset-inline-start:0;height:100dvh}');
  assert.equal(root.first.toString(), '.a{display:flex;gap:8px;inset-inline-start:0;height:100dvh}');
  root.nodes.slice(1).forEach(node => assert.equal(node.name, 'supports'));
});

test('la compilación sigue apuntando a Chrome 79 y carga los rellenos primero', () => {
  const config = read('vite.config.js');
  assert.match(config, /'chrome79'/);
  assert.match(config, /oldTvCss\(\)/);
  for (const entry of ['src/main.jsx', 'src/desktopSignIn.jsx']) {
    assert.match(read(entry).match(/^import .*$/m)[0], /oldTv/, entry);
  }
});

test('los scripts sueltos de index.html no usan sintaxis que Chrome 79 no entiende', () => {
  // Vite no los transforma: un solo `?.` deja la pantalla en blanco en la TV.
  for (const [, code] of read('index.html').matchAll(/<script(?![^>]*(?:src=|json))[^>]*>([\s\S]*?)<\/script>/g)) {
    assert.doesNotMatch(code, /\?\.[a-z_$[(]|\?\?|\|\|=|&&=/i);
  }
});
