import '../components/PlaybackTurnstile.css';

const SCRIPT_URL = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
const MAX_WIDGET_RETRIES = 3;
let loading;

export function loadTurnstile() {
  if (window.turnstile?.render) return Promise.resolve(window.turnstile);
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      const fail = () => {
        window.clearTimeout(timeout);
        script.remove();
        reject(new Error('media_turnstile_unavailable'));
      };
      const timeout = window.setTimeout(fail, 10000);
      script.src = SCRIPT_URL;
      script.async = true;
      script.onerror = fail;
      script.onload = () => {
        if (!window.turnstile?.render) return fail();
        window.clearTimeout(timeout);
        resolve(window.turnstile);
      };
      document.head.append(script);
    }).catch(error => {
      loading = undefined;
      throw error;
    });
  }
  return loading;
}

export async function verifyPlayback({ sitekey, action, guest }, challenge, locale, signal, { quiet = false } = {}) {
  const turnstile = await loadTurnstile();
  if (signal?.aborted) throw signal.reason;
  const spanish = /^es(?:-|$)/i.test(locale);
  const dialog = document.createElement('dialog');
  if (typeof dialog.showModal !== 'function') throw new Error('media_turnstile_unavailable');
  dialog.className = 'playback-verification';
  dialog.setAttribute('aria-labelledby', 'playback-verification-title');
  const heading = document.createElement('h1');
  heading.id = 'playback-verification-title';
  heading.textContent = spanish ? 'Verifica para reproducir' : 'Verify to play';
  const widget = document.createElement('div');
  const form = document.createElement('form');
  form.method = 'dialog';
  const cancel = document.createElement('button');
  cancel.textContent = spanish ? 'Cancelar' : 'Cancel';
  cancel.autofocus = true;
  form.append(cancel);
  dialog.append(heading);
  if (guest) {
    const note = document.createElement('p');
    note.className = 'playback-verification__note';
    note.textContent = spanish
      ? 'Inicia sesión para evitar estas interrupciones al reproducir.'
      : 'Sign in to avoid these interruptions when you play.';
    dialog.append(note);
  }
  dialog.append(widget, form);
  document.body.append(dialog);

  let widgetId;
  let cancelRequest;
  let timeout;
  let errors = 0;
  try {
    return await new Promise((resolve, reject) => {
      const fail = (code = 'media_turnstile_failed') => reject(new Error(code));
      cancelRequest = () => reject(signal.reason);
      signal?.addEventListener('abort', cancelRequest, { once: true });
      dialog.addEventListener('close', () => fail('media_turnstile_required'), { once: true });
      timeout = window.setTimeout(() => fail('media_turnstile_required'), 240000);
      const show = () => {
        if (!dialog.open) dialog.showModal();
      };
      if (!quiet) show();
      widgetId = turnstile.render(widget, {
        sitekey,
        action,
        cData: challenge,
        size: window.innerWidth < 370 ? 'compact' : 'flexible',
        appearance: quiet ? 'interaction-only' : 'always',
        'before-interactive-callback': show,
        theme: 'dark',
        language: 'auto',
        callback: resolve,
        // Devolver true desactiva el reintento propio de Turnstile, así que el
        // reintento va aquí. Los 1xxxxx son de configuración (clave, dominio): no
        // se arreglan reintentando. Los 3xxxxx/6xxxxx (p. ej. 600010) son fallos
        // del desafío en el cliente y suelen pasar al segundo o tercer intento.
        'error-callback': code => {
          const text = String(code || '');
          console.warn('[turnstile] error', text);
          if (/^1\d{5}$/.test(text)) {
            fail('media_turnstile_unavailable');
          } else if (errors < MAX_WIDGET_RETRIES) {
            errors += 1;
            show();
            window.setTimeout(() => {
              if (widgetId !== undefined && dialog.isConnected) turnstile.reset(widgetId);
            }, 600 * errors);
          } else {
            fail('media_turnstile_failed');
          }
          return true;
        },
        'expired-callback': () => fail('media_turnstile_required'),
        'timeout-callback': () => fail('media_turnstile_required'),
      });
    });
  } finally {
    window.clearTimeout(timeout);
    signal?.removeEventListener('abort', cancelRequest);
    if (widgetId !== undefined) turnstile.remove(widgetId);
    if (dialog.open) dialog.close();
    dialog.remove();
  }
}
