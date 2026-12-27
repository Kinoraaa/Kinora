// Publicidad de referencia para revisar el diseño: solo en `vite dev` y con KINORA_ADS_DEMO=1.
// Usa el mismo documento, medida y escalado que un anuncio real; solo cambia lo que pinta la red.
// Verde: a tamaño real. Ámbar: algo reducido. Rojo: tan reducido que ya no se lee.
const FAKE = `
function demoCreative({ width, height }) {
  const small = height < 80;
  return '<ins style="display:flex;flex-direction:' + (small ? 'row' : 'column') + ';align-items:center;justify-content:center;gap:' + (small ? 10 : 6)
    + 'px;box-sizing:border-box;width:' + width + 'px;height:' + height + 'px;border:3px dashed rgba(255,255,255,.75);background:#16834f;color:#fff;'
    + 'font:700 ' + (small ? 15 : 20) + 'px system-ui,sans-serif;text-align:center;text-decoration:none"><b>' + width + ' × ' + height + '</b><small style="font-size:'
    + (small ? 13 : 14) + 'px;font-weight:600"></small></ins><script>setInterval(function(){var e=document.querySelector("ins"),'
    + 's=Math.round(e.getBoundingClientRect().width/e.offsetWidth*100);e.style.background=s>97?"#16834f":s>=75?"#b46a00":"#b3262e";'
    + 'e.lastChild.textContent=s>97?"tamaño real":"reducido al "+s+" %"},300)<' + '/script>';
}
export const adDocument = creative => realAdDocument(creative)
  .replace(/<script src="[^"]+"><\\/script>/, () => demoCreative(creative));
`;

export default function adsDemo() {
  return {
    name: 'kinora-ads-demo',
    apply: 'serve',
    transform(code, id) {
      if (!/\/src\/lib\/ads\.js(\?|$)/.test(id.replace(/\\/g, '/'))) return null;
      const next = code.replace('export function adDocument(', 'function realAdDocument(');
      if (next === code) this.error('ads-demo: no encuentro adDocument en src/lib/ads.js');
      return { code: next + FAKE, map: null };
    }
  };
}
