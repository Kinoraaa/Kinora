// Mismo patrón que `_TV_BROWSER` en streams/media_turnstile.py.
const TV_BROWSER = /smart[-_ ]?tv|hbbtv|tizen|web[o0]s|netcast|\btv\b|\bmitv|\bAFT[A-Z0-9]+\b|bravia|\bshield\b|chromecast|crkey|vidaa|viera|\broku\b|\b[a-z]*stb[a-z]*\d+|\b[24]k\b|streaming box|\bhidpt|\bhi3[57]\d\d/i;

const isAndroidNonPhone = userAgent => /Android/i.test(userAgent) && !/Mobile/i.test(userAgent);

/**
 * Pantalla de televisor: 16:9 y apaisada sin haberla girado. Una tableta suele ser
 * 16:10 o 4:3, y una vertical puesta de lado indica un ángulo de 90°.
 */
function isTvScreen(screen) {
  const { width = 0, height = 0, orientation } = screen || {};
  return width >= 900 && height > 0
    && Math.abs(width / height - 16 / 9) < 0.02
    && orientation?.angle === 0;
}

/**
 * Chrome oculta el modelo («Android 10; K») y algunas TV dicen tener pantalla táctil
 * aunque no la tengan: por eso cuenta también la forma de la pantalla.
 */
export function isTvDevice({ userAgent = '', maxTouchPoints } = window.navigator, screen = globalThis.screen) {
  if (TV_BROWSER.test(userAgent)) return true;
  if (/Android/i.test(userAgent) && maxTouchPoints === 0) return true;
  return isAndroidNonPhone(userAgent) && isTvScreen(screen);
}

/** La app de Kinora para Android TV: lo dice su User-Agent, aunque el puente con la página no cargue. */
export const inTvApp = ({ userAgent = '' } = globalThis.navigator || {}) => / KinoraTV\//.test(userAgent);

/** La app abierta en un televisor de verdad, y no en un celular o una tableta donde también se instala. */
export function isTvAppOnTv(browser = window.navigator, screen = globalThis.screen) {
  if (!inTvApp(browser)) return false;
  const { userAgent, maxTouchPoints } = browser;
  return isTvDevice({ userAgent: userAgent.replace(/ KinoraTV\/.*$/, ''), maxTouchPoints }, screen);
}

/** Equipos que podrían ser una TV: si se atascan en la verificación se les da una salida. */
export function maybeTvDevice({ userAgent = '', maxTouchPoints } = window.navigator) {
  return isAndroidNonPhone(userAgent) || (/X11; Linux|Android/i.test(userAgent) && !maxTouchPoints);
}

/** Pregunta al navegador el modelo real, que Chrome ya no pone en el User-Agent. */
export async function hasTvModel({ userAgent = '', userAgentData } = window.navigator) {
  if (!isAndroidNonPhone(userAgent) || !userAgentData?.getHighEntropyValues) return false;
  try {
    const { model = '' } = await userAgentData.getHighEntropyValues(['model']);
    return TV_BROWSER.test(model);
  } catch {
    return false;
  }
}
