// Estilos para televisores antiguos (LG webOS 6 de 2021 = Chrome 79).
//
// Se escribe CSS normal en `src/`; al compilar, este plugin de PostCSS añade detrás
// de cada regla su equivalente para navegadores viejos dentro de `@supports not (…)`.
// Los navegadores modernos se saltan esos bloques: para ellos no cambia nada.
//
// Chrome 79 descarta la regla ENTERA si no entiende uno de sus selectores, y por eso
// perdía `lite.css` (el modo ligero) y casi todos los `:hover, :focus-visible`.

const OLD_GAP = 'not (inset: 0)'; // < 87: separación en flex, inset-inline
const OLD_SELECTOR = 'not (aspect-ratio: 1)'; // < 88: :is(), :focus-visible, aspect-ratio
const OLD_DVH = 'not (height: 1dvh)';
const OLD_MIX = 'not (color: color-mix(in srgb, red, red))';

/** Parte por comas o espacios sin entrar en paréntesis, corchetes ni comillas. */
export function split(text, separator) {
  const parts = [];
  let depth = 0;
  let quote = '';
  let current = '';
  for (const char of text) {
    if (quote) {
      if (char === quote) quote = '';
    } else if (char === '"' || char === "'") quote = char;
    else if (char === '(' || char === '[') depth += 1;
    else if (char === ')' || char === ']') depth -= 1;
    if (!depth && !quote && (separator === ',' ? char === ',' : /\s/.test(char))) {
      parts.push(current.trim());
      current = '';
    } else current += char;
  }
  parts.push(current.trim());
  return parts.filter(Boolean);
}

function closing(text, open) {
  let depth = 0;
  for (let i = open; i < text.length; i += 1) {
    if (text[i] === '(') depth += 1;
    else if (text[i] === ')' && --depth === 0) return i;
  }
  return -1;
}

/** Un selector → sus equivalentes sin `:is()` ni `:focus-visible`; vacío si usa `:has()`. */
export function oldSelectors(selector) {
  if (selector.includes(':has(')) return [];
  const at = selector.indexOf(':is(');
  if (at < 0) return [selector.replace(/:focus-visible/g, ':focus')];
  const end = closing(selector, at + 3);
  const before = selector.slice(0, at);
  const after = selector.slice(end + 1);
  return split(selector.slice(at + 4, end), ',').flatMap(option => {
    // `.a:is(button)` → `button.a`: la etiqueta va siempre delante.
    const tag = /^[a-z]/i.test(option) && /[^\s>+~]$/.test(before);
    const start = tag ? before.search(/[^\s>+~]+$/) : before.length;
    return oldSelectors(tag ? before.slice(0, start) + option + before.slice(start) + after : before + option + after);
  });
}

/** `color-mix()` → el color que más pesa. */
export function plainColors(value) {
  let out = value;
  for (let at = out.lastIndexOf('color-mix('); at >= 0; at = out.lastIndexOf('color-mix(')) {
    const end = closing(out, at + 9);
    const [, first = '', second = ''] = split(out.slice(at + 10, end), ',');
    const pieces = split(first, ' ');
    const share = pieces.length > 1 ? pieces[pieces.length - 1] : '50%';
    const color = pieces[0];
    const other = split(second, ' ')[0];
    // El porcentaje en una variable (`--pf-paper`) es 0 en el tema normal.
    const weight = Number.parseFloat(share) || 0;
    let result = weight >= 40 && color !== 'transparent' ? color : other;
    if (result === 'transparent' && weight > 0) result = 'rgba(140, 180, 255, 0.14)';
    out = out.slice(0, at) + result + out.slice(end + 1);
  }
  return out;
}

const PAIRS = {
  'margin-inline': ['margin-inline-start', 'margin-inline-end'],
  'padding-inline': ['padding-inline-start', 'padding-inline-end'],
  'margin-block': ['margin-top', 'margin-bottom'],
  'padding-block': ['padding-top', 'padding-bottom']
};
const SIDES = {
  'inset-inline-start': 'left',
  'inset-inline-end': 'right',
  'inset-block-start': 'top',
  'inset-block-end': 'bottom'
};

function insideKeyframes(node) {
  for (let parent = node.parent; parent; parent = parent.parent) {
    if (parent.type === 'atrule' && /keyframes$/.test(parent.name)) return true;
  }
  return false;
}

/** Los `@media` y `@supports` que envuelven a una regla. */
function contextOf(rule) {
  const names = [];
  for (let parent = rule.parent; parent; parent = parent.parent) {
    if (parent.type === 'atrule') names.push(`${parent.name} ${parent.params}`);
  }
  return names.join('|');
}

const MARGIN = /^margin(-(top|bottom|left|right|block|inline)(-(start|end))?)?$/;
const isZero = value => /^0(px)?$/.test(value);
/** Lados con margen distinto de cero que pone una declaración, con su nombre lógico. */
function marginSides({ prop, value }) {
  const [top, right = top, bottom = top, left = right] = split(value, ' ');
  const sides = {
    margin: { 'margin-top': top, 'margin-inline-end': right, 'margin-bottom': bottom, 'margin-inline-start': left },
    'margin-block': { 'margin-top': top, 'margin-bottom': right },
    'margin-inline': { 'margin-inline-start': top, 'margin-inline-end': right },
    'margin-left': { 'margin-inline-start': top },
    'margin-right': { 'margin-inline-end': top }
  }[prop] || { [prop]: top };
  return Object.keys(sides).filter(side => !isZero(sides[side]));
}
/** `.topbar .prompt-bar__field` → `.prompt-bar__field`: la pieza a la que afecta. */
const target = name => split(name.replace(/[>+~]/g, ' '), ' ').pop() || name;

/** Selectores más simples de los que parte uno compuesto o con contexto. */
const bases = name => {
  const piece = target(name);
  const classes = piece.match(/^(\.[\w-]+){2,}$/) ? piece.match(/\.[\w-]+/g) : [];
  return [...classes, ...(piece === name ? [] : [piece])];
};

export default function oldTvCss() {
  return {
    postcssPlugin: 'kinora-old-tv',
    Once(root, { Rule, AtRule }) {
      const rules = [];
      root.walkRules(rule => {
        if (!insideKeyframes(rule)) rules.push(rule);
      });

      // Cómo reparte cada selector sus hijos, por separado en cada `@media`: una
      // ficha es fila en la TV y columna en el celular. `gap` ya iba bien en grid.
      const layout = new Map();
      const withMargin = new Map(); // pieza → lados que en alguna regla tienen margen propio
      const drawn = new Map(); // `::before` que ocupan sitio (true) o van flotando (false)
      const place = (context, name) => {
        const key = `${context}|${name}`;
        if (!layout.has(key)) layout.set(key, {});
        return layout.get(key);
      };
      for (const rule of rules) {
        rule.each(node => {
          if (node.type !== 'decl') return;
          for (const name of rule.selectors) {
            if (MARGIN.test(node.prop)) {
              withMargin.set(target(name), new Set([...(withMargin.get(target(name)) || []), ...marginSides(node)]));
            }
            if (name.endsWith('::before')) {
              if (node.prop === 'content' && !drawn.has(target(name))) drawn.set(target(name), true);
              if (node.prop === 'position' && /absolute|fixed/.test(node.value)) drawn.set(target(name), false);
            }
            const known = place(contextOf(rule), name);
            if (node.prop === 'display') known.flex = /flex/.test(node.value);
            if (node.prop === 'flex-direction') known.column = /^column/.test(node.value);
            if (node.prop === 'flex-flow') known.column = /column/.test(node.value);
            if (node.prop === 'flex-wrap' || node.prop === 'flex-flow') known.wrap = /\bwrap/.test(node.value);
            if (node.prop === 'gap') [known.row, known.gap = known.row] = split(node.value, ' ');
            if (node.prop === 'row-gap') known.row = node.value;
            if (node.prop === 'column-gap') known.gap = node.value;
          }
        });
      }
      // Los márgenes que hacen de `gap` para un selector en su contexto.
      const spacing = (context, name) => {
        // `.barra .campo` parte de lo que ya diga `.campo` a secas.
        // Igual con `.fila.fila--ancha`, que parte de `.fila`.
        const bare = Object.assign({}, ...bases(name).map(item => place('', item)));
        const base = context ? { ...bare, ...place('', name) } : bare;
        const now = { ...base, ...place(context, name) };
        const names = oldSelectors(name);
        const out = [];
        if (now.row === undefined && now.gap === undefined) return out;
        const push = (tail, decls) => out.push([names.map(item => item + tail), decls]);
        const wasFlex = Boolean(base.flex && (base.row !== undefined || base.gap !== undefined));
        const wrapRow = state => Boolean(state.wrap && !state.column);
        if (wasFlex && (!now.flex || wrapRow(base) !== wrapRow(now) || Boolean(base.column) !== Boolean(now.column))) {
          push(wrapRow(base) ? ' > :not(._)' : ' > * + :not(._)', wrapRow(base)
            ? [['margin-inline-end', '0'], ['margin-bottom', '0']]
            : [[base.column ? 'margin-top' : 'margin-inline-start', '0']]);
        }
        if (!now.flex) return out;
        const { row = '0', gap = '0' } = now;
        if (wrapRow(now)) push(' > :not(._)', [['margin-inline-end', gap], ['margin-bottom', row]]);
        else {
          push(' > * + :not(._)', [[now.column ? 'margin-top' : 'margin-inline-start', now.column ? row : gap]]);
          // Un icono seguido de texto suelto: el texto no es un elemento y no lleva margen.
          if (!now.column) {
            out.push([names.flatMap(item => ['svg', 'img', 'i'].map(tag => `${item} > ${tag}:only-child`)),
              [['margin-inline-end', gap]]]);
            push(' > small:only-child', [['margin-inline-start', gap]]);
          }
          if (drawn.get(`${target(name)}::before`)) {
            push('::before', [[now.column ? 'margin-bottom' : 'margin-inline-end', now.column ? row : gap]]);
          }
        }
        return out;
      };

      // `:not(._)` hace que la separación gane al `margin: 0` de los hijos; a cambio, los
      // que sí tienen margen propio (o van en posición absoluta) lo recuperan aquí.
      const ownMargin = rule => {
        const decls = rule.nodes.filter(node => node.type === 'decl');
        const margins = decls.filter(node => MARGIN.test(node.prop));
        // Un `margin: 0` solo cuenta para los lados que otra regla de esa pieza sí separa. Con
        // una etiqueta suelta (`p`) no se sabe si es la misma: ahí gana la separación.
        const undone = new Set(rule.selectors.flatMap(name => (
          /^[.#]/.test(target(name)) ? [...(withMargin.get(target(name)) || [])] : [])));
        const kept = margins.flatMap(node => {
          if (PAIRS[node.prop]) {
            const [start, end = start] = split(node.value, ' ');
            return PAIRS[node.prop].map((side, i) => [side, i ? end : start, node.important]);
          }
          if (!isZero(node.value)) return [[node.prop, node.value, node.important]];
          if (node.prop === 'margin') return [...undone].map(side => [side, '0', node.important]);
          return undone.size ? [[node.prop, '0', node.important]] : [];
        });
        if (kept.length) return kept;
        return decls.some(node => node.prop === 'position' && /absolute|fixed/.test(node.value))
          ? [['margin', '0']] : [];
      };

      for (const rule of rules) {
        const selectors = [...new Set(rule.selectors.flatMap(oldSelectors))];
        const blocks = [];
        const add = (params, names, decls) => {
          if (!names.length || !decls.length) return;
          const inner = new Rule({ selector: names.join(',\n'), source: rule.source });
          decls.forEach(([prop, value, important]) => inner.append({ prop, value, important: Boolean(important), source: rule.source }));
          let block = blocks.find(item => item.params === params);
          if (!block) blocks.push(block = new AtRule({ name: 'supports', params, source: rule.source }));
          block.append(inner);
        };

        if (/:is\(|:focus-visible|:has\(/.test(rule.selector)) {
          add(OLD_SELECTOR, selectors, rule.nodes.filter(node => node.type === 'decl')
            .map(node => [node.prop, node.value, node.important]));
        }

        add(OLD_GAP, selectors.filter(name => !/::|^(html|body|:root)/.test(name)).map(name => `${name}:not(#_)`), ownMargin(rule));

        const get = prop => rule.nodes.filter(node => node.type === 'decl' && node.prop === prop).pop()?.value;
        for (const node of [...rule.nodes]) {
          if (node.type !== 'decl') continue;
          const { prop, value, important } = node;
          if (PAIRS[prop]) {
            const [start, end = start] = split(value, ' ');
            PAIRS[prop].forEach((name, i) => node.cloneBefore({ prop: name, value: i ? end : start }));
            node.remove();
          } else if (SIDES[prop]) {
            add(OLD_GAP, selectors, [[SIDES[prop], value, important]]);
          } else if (/^overflow(-[xy])?$/.test(prop) && value === 'clip') {
            node.cloneBefore({ value: 'hidden' });
          } else if (/\d(d|s|l)vh/.test(value)) {
            add(OLD_DVH, selectors, [[prop, value.replace(/(\d)[dsl]vh/g, '$1vh'), important]]);
          } else if (value.includes('color-mix(')) {
            add(OLD_MIX, selectors, [[prop, plainColors(value), important]]);
          } else if (prop === 'aspect-ratio' && !/img$|::(before|after)$/.test(rule.selector)) {
            const width = get('width');
            if (value === 'auto') {
              add(OLD_SELECTOR, selectors.map(item => `${item}::before`), [['content', 'none']]);
            } else if (width && !/%|auto/.test(width)) {
              add(OLD_SELECTOR, selectors, [['height', `calc(${width} / (${value}))`]]);
            } else if (get('display') !== 'grid') {
              // El relleno vertical en % se mide sobre el ancho: reserva la altura.
              add(OLD_SELECTOR, selectors.map(item => `${item}::before`), [
                ['content', '""'], ['float', 'left'], ['padding-top', `calc(100% / (${value}))`]
              ]);
              add(OLD_SELECTOR, selectors.map(item => `${item}::after`), [
                ['content', '""'], ['display', 'table'], ['clear', 'both']
              ]);
            }
          } else if (prop === 'aspect-ratio' && /img$/.test(rule.selector)) {
            const width = get('width');
            if (width && !/%|auto/.test(width)) add(OLD_SELECTOR, selectors, [['height', `calc(${width} / (${value}))`]]);
          }
        }
        const refines = contextOf(rule) || rule.selectors.some(name => bases(name).length);
        const spaced = refines ? /^(display|flex-(direction|flow|wrap)|(row-|column-)?gap)$/ : /^(row-|column-)?gap$/;
        if (rule.nodes.some(node => node.type === 'decl' && spaced.test(node.prop))) {
          for (const name of rule.selectors) {
            for (const [names, decls] of spacing(contextOf(rule), name)) add(OLD_GAP, names, decls);
          }
        }
        if (blocks.length) rule.after(blocks);
      }
    }
  };
}
oldTvCss.postcss = true;
