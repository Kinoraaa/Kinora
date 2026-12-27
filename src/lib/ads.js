import { useEffect, useState } from 'react';
import { canShowPersonalizedAds } from './cookies';

/**
 * Inventario publicitario de Kinora.
 *
 * Solo se sirve Adsterra. HilltopAds se retiró por completo (banners, in-page
 * push y preroll VAST): sus hosts dejaron de usarse y quedan huecos vacíos
 * listos para pegar los tags nuevos de Adsterra.
 *
 * Un slot con cadena vacía no pinta nada: `<AdSlot>` devuelve null y el layout
 * no reserva espacio, así que la web se ve igual mientras esperamos el código.
 */
export const AD_SLOTS = Object.freeze({
  bannerPc: '', // ← Adsterra: banner de escritorio (ficha / reproductor)
  mobile: '', // ← Adsterra: banner móvil (barra superior)
  inPagePush: '', // ← Adsterra: in-page push (si se decide reactivar)
  videoMultitag: '' // ← Adsterra: multitag de vídeo
});

/** Tag VAST del preroll del reproductor. Vacío = arranque directo, sin anuncio. */
export const PREROLL_VAST = '';

/** ¿El usuario autorizó publicidad no esencial? Reacciona al aviso de cookies. */
/**
 * La publicidad contextual / de red se muestra siempre (sin depender del
 * banner de cookies). El consentimiento solo afecta personalización extra
 * si la red lo soporta; el inventario base no se bloquea.
 */
export function useAdConsent() {
  return true;
}

/** Preferencia de personalización (cookies advertising) — informativo. */
export function useAdPersonalization() {
  const [allowed, setAllowed] = useState(() => {
    if (typeof window === 'undefined') return false;
    return canShowPersonalizedAds();
  });
  useEffect(() => {
    const sync = () => setAllowed(canShowPersonalizedAds());
    window.addEventListener('kinora:consent', sync);
    return () => window.removeEventListener('kinora:consent', sync);
  }, []);
  return allowed;
}

/**
 * Creatividades de Adsterra en formato iframe.
 *
 * El tag declara `atOptions` como variable global: dos creatividades en la
 * misma página se pisaban entre sí y una de las dos quedaba vacía. Por eso
 * cada hueco se pinta dentro de su propio documento (ver `AdFrame`), con su
 * propia copia de la configuración.
 */
export const AD_CREATIVES = Object.freeze({
  poster: { key: '4275c68c6ee35a879cd6382f900abf9a', width: 160, height: 300 },
  // Banner horizontal para la fila compacta de la ficha.
  rect: { key: '41f4b1cc732ff5d5b80d57b5a5dec216', width: 468, height: 60 },
  // Columna lateral del reproductor (episodios / relacionados).
  square: { key: '1337159a0ea97857a2eff9fb03678106', width: 300, height: 250 },
  leaderboard: { key: 'e7b8637fdc4443ce7481ae8f3e40f138', width: 728, height: 90 },
  mobile: { key: 'c56483621622a37e33986363fd3151ef', width: 320, height: 50 },
  halfBanner: { key: '41f4b1cc732ff5d5b80d57b5a5dec216', width: 468, height: 60 },
  skyscraper: { key: '3accf7e21c2e3d3f594523d1839b8452', width: 160, height: 600 }
});

/**
 * Documento aislado con una creatividad. El script de la red escribe su iframe
 * en este documento; al final centramos y escalamos el resultado para que
 * encaje en el hueco sin deformarse ni recortarse.
 */
export function adDocument({ key, width, height }) {
  const options = JSON.stringify({ key, format: 'iframe', height, width, params: {} });
  return (
    '<!doctype html><html><head><meta charset="utf-8"><style>' +
    'html,body{margin:0;height:100%;background:transparent;overflow:hidden}' +
    'body{display:flex;align-items:center;justify-content:center}body>*{flex:none}' +
    '</style></head><body>' +
    `<script>atOptions=${options};</script>` +
    `<script src="https://bancadeltempoidea.org/22/${key}"></script>` +
    '<script>(function(){var W=' + width + ',H=' + height + ',tries=0;' +
    // La red no siempre respeta atOptions: se mide el nodo real para escalarlo.
    // Con W/H fijos un banner más grande que el hueco se recortaba.
    'function fit(){var el=document.querySelector("body iframe,body ins,body img,body>div,body>a,body>span");' +
    'if(!el){if(++tries<80)setTimeout(fit,250);return;}' +
    // Se mide sin escala: si no, la segunda pasada medía el anuncio ya reducido y lo devolvía a su tamaño, cortado.
    'el.style.transform="none";var r=el.getBoundingClientRect(),w=r.width||el.offsetWidth||W,h=r.height||el.offsetHeight||H;' +
    'var s=Math.min(1,window.innerWidth/w,window.innerHeight/h);' +
    'el.style.transformOrigin="center center";el.style.transform="scale("+s+")";}' +
    'fit();setTimeout(fit,1200);setTimeout(fit,3000);addEventListener("resize",fit);})();</script></body></html>'
  );
}

/** Media query reactiva; segura en el primer render (SSR / build). */
export function useMediaQuery(query = '') {
  const [matches, setMatches] = useState(() => {
    if (typeof window === 'undefined' || !query) return false;
    return window.matchMedia(query).matches;
  });

  useEffect(() => {
    if (!query || typeof window === 'undefined') return undefined;
    const mql = window.matchMedia(query);
    const sync = () => setMatches(mql.matches);
    sync();
    mql.addEventListener?.('change', sync);
    return () => mql.removeEventListener?.('change', sync);
  }, [query]);

  return matches;
}

/**
 * Inserta el tag tal como lo entrega la red: un script puente que se inserta
 * en el contenedor para que el script externo encuentre su punto de anclaje.
 */
export function injectAdScript(host, src, settings = {}) {
  if (!host || !src) return;
  const inline = document.createElement('script');
  inline.setAttribute('data-kinora-ad-tag', '1');
  inline.textContent = `(function(settings){var d=document,s=d.createElement('script'),l=d.currentScript;s.settings=settings||{};s.src=${JSON.stringify(
    src
  )};s.async=true;s.referrerPolicy='no-referrer-when-downgrade';l.parentNode.insertBefore(s,l);})(${JSON.stringify(
    settings || {}
  )});`;
  host.appendChild(inline);
}

/** Baliza de impresión del VAST (no necesita CORS). */
export function fireAdPixel(url) {
  if (!url || typeof window === 'undefined') return;
  try {
    const img = new Image();
    img.referrerPolicy = 'no-referrer-when-downgrade';
    img.src = url;
  } catch {
    /* el bloqueador de anuncios puede impedirlo */
  }
}

const parseMedia = node => ({
  url: (node.textContent || '').trim(),
  type: (node.getAttribute('type') || '').toLowerCase(),
  width: Number(node.getAttribute('width')) || 0,
  height: Number(node.getAttribute('height')) || 0
});

/**
 * Descarga y resuelve el primer anuncio lineal del tag VAST.
 * Devuelve el MP4/WebM, el click-through y la baliza de impresión.
 *
 * Sin `PREROLL_VAST` (hoy, mientras no haya tag de Adsterra) lanza de
 * inmediato: el reproductor arranca sin contar los 7 s de espera.
 */
export async function loadVastPreroll({ signal, viewportWidth = 0 } = {}) {
  if (!PREROLL_VAST) throw new Error('VAST no configurado');

  const response = await fetch(PREROLL_VAST, {
    signal,
    credentials: 'omit',
    cache: 'no-store'
  });
  if (!response.ok) throw new Error(`VAST HTTP ${response.status}`);

  const xml = await response.text();
  if (!xml.includes('<VAST') && !xml.includes('<vast')) {
    throw new Error('VAST vacío');
  }

  const doc = new DOMParser().parseFromString(xml, 'text/xml');
  const ad = [...doc.querySelectorAll('Ad')].find(node => node.querySelector('MediaFile'));
  if (!ad) throw new Error('VAST sin creatividades');
  const target = viewportWidth > 0 && viewportWidth < 760 ? 360 : 720;
  const media = [...ad.querySelectorAll('MediaFile')]
    .map(parseMedia)
    .filter(item => item.url && (!item.type || item.type.startsWith('video/')))
    .sort((a, b) => {
      const aMp4 = a.type === 'video/mp4' || /\.mp4($|\?)/i.test(a.url);
      const bMp4 = b.type === 'video/mp4' || /\.mp4($|\?)/i.test(b.url);
      if (aMp4 !== bMp4) return aMp4 ? -1 : 1;
      return Math.abs(a.height - target) - Math.abs(b.height - target);
    })[0];

  if (!media) throw new Error('VAST sin media reproducible');

  return {
    mediaUrl: media.url,
    clickThrough: (ad.querySelector('ClickThrough')?.textContent || '').trim(),
    impression: (ad.querySelector('Impression')?.textContent || '').trim(),
    duration: (ad.querySelector('Duration')?.textContent || '').trim()
  };
}

/** Intervalo por defecto para reinyectar tags (recurrencia de impresiones). */
export const AD_REFRESH_MS = 90_000;