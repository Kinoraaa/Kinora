// Cliente de la sección Eventos: permisos, salas y moderación.
// Todo pasa por la cookie de sesión; el servidor decide quién puede crear.

const LIVE_ROOMS_API = '/api/live-rooms';

// Esperas entre reintentos de lectura: cubren el arranque en frío del backend
// y el túnel que aún no está listo, que cortan la primera petición.
const RETRY_DELAYS = [600, 1500, 3000];

async function request(path, body, attempt = 0) {
  let res;
  try {
    res = await fetch(path, {
      method: body ? 'POST' : 'GET',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      credentials: 'same-origin',
      cache: 'no-store'
    });
  } catch {
    // Al abrir el enlace desde WhatsApp/Instagram en Android la primera
    // petición se corta a veces (la pestaña aún se está montando): un par de
    // reintentos cortos evitan que la sala quede en "Failed to fetch".
    if (!body && attempt < RETRY_DELAYS.length) {
      await new Promise(resolve => setTimeout(resolve, RETRY_DELAYS[attempt]));
      return request(path, body, attempt + 1);
    }
    const error = new Error(body
      ? 'No se pudo confirmar la operación. Recarga la lista de eventos antes de repetirla: puede haberse completado. Si persiste, comprueba tu sesión y si el navegador bloquea la petición.'
      : 'No se pudo conectar con Kinora. Puede ser un corte del servidor, de la red o un bloqueo del navegador.');
    error.code = 'network';
    throw error;
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!data) {
    // El servidor respondió algo que no es JSON (un 502 del proxy, la página
    // de un challenge, un 500 sin cuerpo). No es la red del usuario: se dice
    // el código real en vez de mandarlo a «revisa tu conexión».
    const code = res.status === 401 ? 'login_required' : `http_${res.status}`;
    const error = new Error(code);
    error.code = code;
    error.status = res.status;
    throw error;
  }
  if (!res.ok || data.ok === false) {
    const error = new Error(data.error || 'server');
    error.code = data.error || 'server';
    error.status = res.status;
    throw error;
  }
  return data;
}

export const fetchEvents = () => request(LIVE_ROOMS_API);

export const fetchEvent = id => request(`${LIVE_ROOMS_API}/view?id=${encodeURIComponent(id || '')}`);

export const createEvent = payload => request(LIVE_ROOMS_API, payload);

export const updateEvent = payload => request(`${LIVE_ROOMS_API}/update`, payload);

export const moderateEvent = payload => request(`${LIVE_ROOMS_API}/moderate`, payload);

/** Finaliza el evento y quema el enlace: la sala deja de existir para todos. */
export const endEvent = id => request(`${LIVE_ROOMS_API}/end`, { id });

export const setEventAccess = payload => request(`${LIVE_ROOMS_API}/access`, payload);

/** Enlace de invitación absoluto del evento. */
export function inviteUrl(event) {
  const path = event?.path || (event?.id ? `/evento/${event.id}` : '');
  if (typeof window === 'undefined') return path;
  return `${window.location.origin}${path}`;
}

/** Etiqueta del tipo de pantalla, para el chip del slot. */
export const SOURCE_LABEL = { youtube: 'YouTube', twitch: 'Twitch', kick: 'Kick' };
