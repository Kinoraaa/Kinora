import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useState } from 'react';
import { hasTvModel, isTvAppOnTv, isTvDevice } from './tvDevice';

const STORAGE_KEY = 'kinora:tv-mode';
const LITE_KEY = 'kinora:lite-mode';
const TV_COOKIE = 'kinora_tv';
// Teclas del control remoto que devuelven la navegación por foco.
const REMOTE_KEYS = new Set(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'OK', 'Select', 'Enter']);
const REMOTE_CODES = new Set([13, 37, 38, 39, 40]);
// Desplazamiento mínimo para contar como ratón: Chrome envía mousemove
// sin movimiento cuando la página se desplaza bajo un cursor quieto.
const POINTER_TRAVEL = 6;

const TvModeContext = createContext({ active: false, lite: false, optimized: false, fixed: false, toggle: () => {}, setOptimized: () => {} });

function readFlag(key) {
  try {
    const saved = window.localStorage.getItem(key);
    if (saved === 'on' || saved === 'off') return saved === 'on';
  } catch {
    // Algunos navegadores de TV restringen el almacenamiento local.
  }
  return null;
}

function writeFlag(key, on) {
  try {
    window.localStorage.setItem(key, on ? 'on' : 'off');
  } catch {
    // El modo se conserva durante la sesión aunque no se pueda guardar.
  }
}

/** El servidor no le pide a una TV la verificación de Cloudflare, que ahí no termina de cargar. */
function markTv(active) {
  const on = active || isTvDevice();
  const secure = window.location.protocol === 'https:' ? '; Secure' : '';
  document.cookie = `${TV_COOKIE}=${on ? 1 : ''}; Path=/; SameSite=Lax; Max-Age=${on ? 31536000 : 0}${secure}`;
}

function initialMode() {
  // En la app instalada en un televisor no se puede apagar: sin él, «Atrás» cerraba la app, las
  // flechas no llegaban a los botones y la página cargaba con todos los efectos.
  const active = isTvAppOnTv() || (readFlag(STORAGE_KEY) ?? isTvDevice());
  markTv(active);
  return active;
}

/**
 * Modo TV = navegación con control remoto + página ligera (sin efectos).
 * «Optimizar página» (Ajustes) activa solo la parte ligera. Si en modo TV se
 * usa un ratón (o el puntero de un control tipo Magic Remote), se marca
 * `data-tv-pointer` y la página deja de mover el foco y de pintar el contorno
 * de TV hasta que vuelva a pulsarse una flecha.
 */
export function TvModeProvider({ children }) {
  const [active, setActive] = useState(initialMode);
  const [optimized, setOptimizedState] = useState(() => readFlag(LITE_KEY) === true);
  const [fixed] = useState(() => isTvAppOnTv());
  const lite = active || optimized;

  useEffect(() => {
    // Si la persona ya eligió activar o quitar el modo TV, se respeta.
    if (readFlag(STORAGE_KEY) !== null || isTvDevice()) return undefined;
    let cancelled = false;
    hasTvModel().then(isTv => {
      if (cancelled || !isTv || readFlag(STORAGE_KEY) !== null) return;
      writeFlag(STORAGE_KEY, true);
      markTv(true);
      setActive(true);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useLayoutEffect(() => {
    if (!active) return undefined;
    document.documentElement.setAttribute('data-tv-mode', '');
    return () => document.documentElement.removeAttribute('data-tv-mode');
  }, [active]);

  useLayoutEffect(() => {
    if (!lite) return undefined;
    document.documentElement.setAttribute('data-lite', '');
    return () => document.documentElement.removeAttribute('data-lite');
  }, [lite]);

  useEffect(() => {
    if (!active) return undefined;
    const root = document.documentElement;
    let travel = 0;
    const usePointer = () => {
      travel = 0;
      if (!root.hasAttribute('data-tv-pointer')) root.setAttribute('data-tv-pointer', '');
    };
    const onMove = event => {
      if (event.pointerType && event.pointerType !== 'mouse') return;
      travel += Math.abs(event.movementX || 0) + Math.abs(event.movementY || 0);
      if (travel >= POINTER_TRAVEL) usePointer();
    };
    const onDown = event => {
      if (event.pointerType === 'mouse' && event.isTrusted) usePointer();
    };
    const onKey = event => {
      travel = 0;
      if (REMOTE_KEYS.has(event.key) || REMOTE_CODES.has(event.keyCode)) root.removeAttribute('data-tv-pointer');
    };
    window.addEventListener('pointermove', onMove, { passive: true });
    window.addEventListener('pointerdown', onDown, { passive: true });
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerdown', onDown);
      window.removeEventListener('keydown', onKey, true);
      root.removeAttribute('data-tv-pointer');
    };
  }, [active]);

  const value = useMemo(() => ({
    active,
    lite,
    optimized,
    fixed,
    toggle() {
      if (fixed) return;
      writeFlag(STORAGE_KEY, !active);
      markTv(!active);
      setActive(!active);
    },
    setOptimized(on) {
      writeFlag(LITE_KEY, on);
      setOptimizedState(Boolean(on));
    }
  }), [active, lite, optimized, fixed]);
  return <TvModeContext.Provider value={value}>{children}</TvModeContext.Provider>;
}

export const useTvMode = () => useContext(TvModeContext);
