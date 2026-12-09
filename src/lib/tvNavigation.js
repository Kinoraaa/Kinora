import { useEffect, useLayoutEffect, useRef } from 'react';

const FOCUSABLE = 'button, a[href], input:not([type="hidden"]), select, textarea, summary, [tabindex], [contenteditable="true"]';
const UNAVAILABLE = '[hidden], [inert], [aria-hidden="true"], fieldset:disabled';
const DIRECTIONS = {
  ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
  37: [-1, 0], 39: [1, 0], 38: [0, -1], 40: [0, 1]
};
const BACK_KEYS = new Set(['Escape', 'BrowserBack', 'GoBack', 'Back']);
const EDITORS = 'textarea, select, [contenteditable]:not([contenteditable="false"]), input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=range])';
const isBackKey = event => BACK_KEYS.has(event.key) || event.keyCode === 461 || event.keyCode === 10009;
const skipKey = event => event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey;
const fullscreenElement = () => document.fullscreenElement || document.webkitFullscreenElement;
// Con ratón (o puntero del control) no se mueve el foco por cuenta propia.
const pointerMode = () => document.documentElement.hasAttribute('data-tv-pointer');

// Las flechas salen de un campo de texto cuando ya no tienen nada que mover
// dentro de él: antes el buscador atrapaba el foco y solo «Atrás» lo liberaba.
function leavesEditor(node, [dx, dy]) {
  if (node.matches('select')) return Boolean(dx);
  if (node.isContentEditable) return false;
  let start;
  let end;
  try {
    start = node.selectionStart;
    end = node.selectionEnd;
  } catch {
    return true;
  }
  if (start == null) return true;
  if (start !== end) return false;
  const value = node.value || '';
  const multiline = node.tagName === 'TEXTAREA';
  if (dx < 0) return start === 0;
  if (dx > 0) return end === value.length;
  if (!multiline) return true;
  return dy < 0 ? !value.slice(0, start).includes('\n') : !value.slice(end).includes('\n');
}

function canFocus(node) {
  return node instanceof HTMLElement && node.tabIndex >= 0 && !node.matches(':disabled, [aria-disabled="true"]') &&
    !node.closest(UNAVAILABLE) && node.getClientRects().length > 0 &&
    window.getComputedStyle(node).visibility === 'visible';
}

const focusables = scope => Array.from(scope.querySelectorAll(FOCUSABLE)).filter(canFocus);
const focusKey = node => node.getAttribute('data-tv-focus-key');

function focus(node) {
  if (!node) return;
  node.focus({ preventScroll: true });
  node.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

function firstTarget(scope) {
  const main = scope === document ? document.querySelector('main') : scope;
  const targets = focusables(main || scope);
  return targets.find(node => node.hasAttribute('data-tv-start')) ||
    targets.find(node => node.classList.contains('chroma-card')) ||
    targets[0] || (scope === document ? focusables(document)[0] : null);
}

function nextTarget(scope, current, [dx, dy]) {
  const from = current.getBoundingClientRect();
  const fromX = (from.left + from.right) / 2;
  const fromY = (from.top + from.bottom) / 2;
  let best = null;
  let bestAligned = false;
  let bestDistance = Infinity;
  for (const candidate of focusables(scope)) {
    if (candidate === current || candidate.contains(current)) continue;
    const to = candidate.getBoundingClientRect();
    const x = (to.left + to.right) / 2 - fromX;
    const y = (to.top + to.bottom) / 2 - fromY;
    const forward = x * dx + y * dy;
    if (forward < 3) continue;

    const aligned = dx
      ? to.bottom > from.top && to.top < from.bottom
      : to.right > from.left && to.left < from.right;
    // Alineados: manda la distancia entre bordes (los centros saltaban una
    // fila estrecha, p. ej. el buscador bajo un reproductor ancho).
    const gap = dx ? (dx > 0 ? to.left - from.right : from.left - to.right)
      : (dy > 0 ? to.top - from.bottom : from.top - to.bottom);
    const distance = aligned
      ? Math.max(0, gap) + 0.5 * Math.abs(dx ? y : x)
      : forward + 2 * Math.abs(dx ? y : x);
    if ((!bestAligned && aligned) || (aligned === bestAligned && distance < bestDistance)) {
      best = candidate;
      bestAligned = aligned;
      bestDistance = distance;
    }
  }
  return best;
}

function activeModal() {
  return Array.from(document.querySelectorAll('[aria-modal="true"]')).reverse()
    .find(node => node.getClientRects().length && !node.closest(UNAVAILABLE));
}

export function useTvNavigation({ active, currentRoute, ready, onBack }) {
  const saved = useRef(new Map());
  const route = useRef(null);
  const lastFocus = useRef(null);
  const focusedRoute = useRef(null);
  const back = useRef(null);

  useLayoutEffect(() => {
    route.current = currentRoute;
    back.current = onBack;
  }, [currentRoute, onBack]);

  useEffect(() => {
    if (!active || !ready) return undefined;
    let retry = 0;
    const frame = requestAnimationFrame(() => {
      if (pointerMode()) return;
      const modal = activeModal();
      const current = document.activeElement;
      if (canFocus(current) && (modal ? modal.contains(current) : (!focusedRoute.current || focusedRoute.current === currentRoute))) return;
      const key = saved.current.get(currentRoute);
      const previous = !modal && key && focusables(document).find(node => focusKey(node) === key);
      const target = previous || firstTarget(modal || document);
      focus(target);
      if (previous || modal || target?.hasAttribute('data-tv-start')) return;
      // El reproductor se carga aparte: si el destino principal aún no existía,
      // el foco caía en «Volver» y un OK sacaba al usuario de la página.
      let tries = 0;
      retry = window.setInterval(() => {
        const start = document.activeElement === target && !pointerMode() &&
          focusables(document.querySelector('main') || document).find(node => node.hasAttribute('data-tv-start'));
        if (start) focus(start);
        if (start || ++tries >= 12 || document.activeElement !== target) window.clearInterval(retry);
      }, 150);
    });
    return () => {
      cancelAnimationFrame(frame);
      window.clearInterval(retry);
    };
  }, [active, currentRoute, ready]);

  useEffect(() => {
    if (!active) return undefined;
    function remember(event) {
      const node = event.target;
      if (!canFocus(node) || node.closest('[aria-modal="true"]')) return;
      lastFocus.current = node;
      focusedRoute.current = route.current;
      const key = focusKey(node);
      saved.current.delete(route.current);
      if (!key) return;
      saved.current.set(route.current, key);
      if (saved.current.size > 40) saved.current.delete(saved.current.keys().next().value);
    }

    function dismissPopover(event) {
      if (skipKey(event) || !isBackKey(event)) return;
      // Algunos desplegables procesan Escape en document antes de que llegue a window.
      const scope = activeModal() || fullscreenElement() || document;
      const expanded = Array.from(scope.querySelectorAll('[data-tv-back][aria-expanded="true"]')).find(canFocus);
      if (!expanded) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.repeat) return;
      expanded.click();
      focus(expanded);
    }

    function onKey(event) {
      if (skipKey(event)) return;
      const direction = DIRECTIONS[event.key] || DIRECTIONS[event.keyCode];
      const isBack = isBackKey(event);
      const alternativeOk = event.key === 'OK' || event.key === 'Select' || (event.keyCode === 13 && event.key !== 'Enter');
      const isOk = alternativeOk || event.key === 'Enter';
      if (!direction && !isBack && !isOk) return;

      const current = document.activeElement;
      const modal = activeModal();
      const fullscreen = fullscreenElement();
      const scope = modal || fullscreen || document;
      if (isBack) {
        if (event.repeat) {
          event.preventDefault();
          return;
        }
        if (modal) {
          if (!event.isTrusted && event.key === 'Escape') return;
          const close = modal.querySelector('[data-tv-close]');
          if (close) close.click();
          else if (event.key !== 'Escape') {
            modal.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
          }
          requestAnimationFrame(() => {
            if (!activeModal() && !canFocus(document.activeElement) && canFocus(lastFocus.current)) {
              focus(lastFocus.current);
            }
          });
          if (!close && event.key === 'Escape') return;
        } else if (fullscreen) {
          if (document.exitFullscreen) document.exitFullscreen().catch(() => {});
          else document.webkitExitFullscreen?.();
        } else if (current?.matches(EDITORS)) {
          current.blur();
          focus(firstTarget(document));
        } else if (back.current) back.current();
        else return;
        event.preventDefault();
        return;
      }

      if (!canFocus(current) || !scope.contains(current)) {
        const target = firstTarget(scope);
        if (target) {
          event.preventDefault();
          focus(target);
        }
        return;
      }
      if (current.matches(EDITORS) && !(direction && leavesEditor(current, direction))) return;
      if (alternativeOk && current.matches('button, a[href], summary, input[type=checkbox], input[type=radio]')) {
        event.preventDefault();
        if (!event.repeat) current.click();
        return;
      }
      if (!direction || current.matches('[role="slider"]') || (direction[0] && current.matches('input[type=range]'))) return;
      const next = nextTarget(scope, current, direction);
      if (!next) return;
      event.preventDefault();
      focus(next);
    }

    document.addEventListener('focusin', remember);
    window.addEventListener('keydown', dismissPopover, true);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('focusin', remember);
      window.removeEventListener('keydown', dismissPopover, true);
      window.removeEventListener('keydown', onKey);
    };
  }, [active]);
}
