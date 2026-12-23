// Funciones que faltan en televisores de 2020-2021 (LG webOS 6 = Chrome 79).
// Va lo primero en cada entrada; en un navegador actual no hace nada.
// La sintaxis la adapta Vite (`build.target`) y los estilos `scripts/old-tv-css.mjs`.

const define = (target, name, value) => {
  if (target && !(name in target)) Object.defineProperty(target, name, { value, writable: true, configurable: true });
};

function at(index) {
  const position = Math.trunc(index) || 0;
  return this[position < 0 ? this.length + position : position];
}

define(Object, 'hasOwn', (object, key) => Object.prototype.hasOwnProperty.call(object, key));
[Array, String, Object.getPrototypeOf(Int8Array)].forEach(type => define(type.prototype, 'at', at));

function replaceChildren(...nodes) {
  while (this.lastChild) this.removeChild(this.lastChild);
  this.append(...nodes);
}
if (typeof Element !== 'undefined') {
  [Element, Document, DocumentFragment].forEach(type => define(type.prototype, 'replaceChildren', replaceChildren));
}

// Sin `signal.reason`, `throw signal.reason` lanzaba `undefined` y rompía los `catch`.
if (typeof AbortSignal !== 'undefined' && !('reason' in AbortSignal.prototype)) {
  const reasons = new WeakMap();
  const abort = AbortController.prototype.abort;
  AbortController.prototype.abort = function abortWithReason(reason) {
    if (!this.signal.aborted) {
      reasons.set(this.signal, reason === undefined ? new DOMException('Aborted', 'AbortError') : reason);
    }
    return abort.call(this);
  };
  Object.defineProperty(AbortSignal.prototype, 'reason', {
    configurable: true,
    get() { return reasons.get(this); }
  });
}
