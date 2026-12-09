/**
 * Resolución de los efectos de tarjeta.
 *
 * Antes cada efecto tenía un tope fijo de píxeles pensado para portátiles: en
 * monitores grandes o HiDPI el buffer se estiraba 3-4× y se veía pixelado.
 * Ahora la meta es la resolución real de la pantalla (hasta `cap` píxeles de
 * dispositivo por píxel CSS) y, en los efectos que calculan cada píxel en JS,
 * un presupuesto que se adapta a lo que de verdad tarda cada fotograma.
 */

/** Píxeles de dispositivo por píxel CSS, limitados a `cap`. */
export const displayDensity = (cap = 2) => Math.max(1, Math.min(cap, globalThis.devicePixelRatio || 1));

/** Escala (buffer / CSS) que respeta la densidad de pantalla y un máximo de píxeles. */
export function bufferScale(cssWidth, cssHeight, maxPixels, cap = 2) {
  if (!cssWidth || !cssHeight) return 1;
  return Math.min(displayDensity(cap), Math.sqrt(maxPixels / (cssWidth * cssHeight)));
}

/**
 * Presupuesto de píxeles que se ajusta solo.
 *
 * Mide el coste medio por píxel y elige cuántos píxeles caben en `targetMs`.
 * Solo sube cuando el buffer está limitado por el presupuesto (si ya iguala la
 * pantalla no sirve de nada) y, si un nivel resultó lento, no vuelve a él.
 */
export function createPixelBudget({ initial, min, max, targetMs, slowMs = targetMs * 1.8, samples = 18 }) {
  let budget = initial;
  let ceiling = max;
  let average = 0;
  let count = 0;

  return {
    get pixels() {
      return budget;
    },
    /** `cost`: ms del fotograma; `used`: píxeles pintados. true si cambió el presupuesto. */
    sample(cost, used) {
      average = count ? average + (cost - average) * .2 : cost;
      if (++count < samples) return false;
      count = 0;
      const perPixel = average / Math.max(1, used);
      let next = budget;
      if (average > slowMs) {
        next = Math.max(min, Math.min(budget * .7, targetMs / perPixel));
        ceiling = Math.max(min, next * 1.15);
      } else if (used >= budget * .9) {
        const ideal = Math.min(ceiling, targetMs / perPixel);
        if (ideal > budget * 1.3) next = ideal;
      }
      if (next === budget) return false;
      budget = Math.round(next);
      return true;
    },
  };
}
