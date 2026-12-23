import { useEffect, useState } from 'react';

// Lo poco que la portada usaba de la librería `motion`: sin esto bajaban
// ~70 kB para animar un solo icono. El reproductor la sigue cargando aparte.

/** cubic-bezier(0.77, 0, 0.175, 1): avance 0–1 → posición 0–1. */
export function easeInOutStrong(x) {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  const curve = (a, b, t) => 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t ** 3;
  let low = 0;
  let high = 1;
  for (let i = 0; i < 18; i += 1) {
    const middle = (low + high) / 2;
    if (curve(0.77, 0.175, middle) < x) low = middle;
    else high = middle;
  }
  return curve(0, 1, (low + high) / 2);
}

const REDUCED = '(prefers-reduced-motion: reduce)';

export function useReducedMotion() {
  const [reduced, setReduced] = useState(() => Boolean(window.matchMedia?.(REDUCED).matches));
  useEffect(() => {
    const query = window.matchMedia?.(REDUCED);
    const update = () => setReduced(query.matches);
    query?.addEventListener?.('change', update);
    return () => query?.removeEventListener?.('change', update);
  }, []);
  return reduced;
}
