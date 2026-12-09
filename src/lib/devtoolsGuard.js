// Disuasor de herramientas de desarrollo (solo producción).
//
// No es una protección real: quien sepa desactivar los puntos de interrupción
// (Ctrl+F8 en Chrome) o use un proxy lo salta. Sirve para frenar al curioso que
// abre F12 para copiar enlaces: bloquea los atajos, y si las DevTools están
// abiertas el `debugger` detiene la página cada segundo, se pausan los videos y
// se tapa la interfaz hasta que se cierren.

const PAUSE_MS = 120;
const CHECK_MS = 1000;
const LOCAL_HOSTS = ['localhost', '127.0.0.1', '[::1]'];

function blockedShortcut(e) {
  const key = (e.key || '').toLowerCase();
  if (key === 'f12') return true;
  const mod = e.ctrlKey || e.metaKey;
  if (mod && (e.shiftKey || e.altKey) && ['i', 'j', 'c'].includes(key)) return true;
  return mod && key === 'u'; // ver código fuente
}

function overlay() {
  const en = !(navigator.language || '').toLowerCase().startsWith('es');
  const el = document.createElement('div');
  el.setAttribute('role', 'alert');
  el.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;'
    + 'justify-content:center;padding:24px;text-align:center;background:#0a0f1a;color:#e8edf5;'
    + 'font:600 18px/1.5 system-ui,sans-serif';
  el.textContent = en
    ? 'Developer tools are not allowed on Kinora. Close them to keep watching.'
    : 'Las herramientas de desarrollo no están permitidas en Kinora. Ciérralas para seguir viendo.';
  return el;
}

export function installDevtoolsGuard() {
  if (!import.meta.env.PROD || LOCAL_HOSTS.includes(location.hostname)) return;

  window.addEventListener('keydown', e => {
    if (!blockedShortcut(e)) return;
    e.preventDefault();
    e.stopPropagation();
  }, true);

  let cover = null;
  const check = () => {
    const start = performance.now();
    // eslint-disable-next-line no-debugger
    debugger; // sin DevTools no hace nada; con ellas abiertas detiene aquí
    const open = performance.now() - start > PAUSE_MS;
    if (open && !cover) {
      cover = overlay();
      document.body.appendChild(cover);
      document.querySelectorAll('video').forEach(v => { try { v.pause(); } catch { /* nada */ } });
    } else if (!open && cover) {
      cover.remove();
      cover = null;
    }
  };
  setInterval(check, CHECK_MS);
}
