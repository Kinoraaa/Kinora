/**
 * Configuración de autenticación.
 *
 * Puede venir de dos sitios:
 *  1. Variables de compilación de Vite (`VITE_GOOGLE_CLIENT_ID`, ...).
 *  2. Configuración inyectada en runtime por el host (`window.KINORA_AUTH`),
 *     útil en alojamientos estáticos donde no se quiere recompilar.
 *
 * No guardes secretos aquí: Google y Discord se usan como clientes públicos.
 * El client secret de Discord, si algún día se usa, debe vivir solo en el
 * servidor (ver AUTH_SETUP.md).
 */

const runtime =
  typeof window !== 'undefined' && window.KINORA_AUTH && typeof window.KINORA_AUTH === 'object'
    ? window.KINORA_AUTH
    : {};

const base = import.meta.env.BASE_URL || '/';

const derivedDiscordRedirect =
  typeof window !== 'undefined'
    ? new URL(`${base}auth/discord-callback.html`, window.location.origin).href
    : '';

const clean = value => (typeof value === 'string' ? value.trim() : '');

export const AUTH_CONFIG = {

  googleClientId: clean(runtime.googleClientId) || clean(import.meta.env.VITE_GOOGLE_CLIENT_ID),
  discordClientId: clean(runtime.discordClientId) || clean(import.meta.env.VITE_DISCORD_CLIENT_ID),
  discordRedirectUri:
    clean(runtime.discordRedirectUri) ||
    clean(import.meta.env.VITE_DISCORD_REDIRECT_URI) ||
    derivedDiscordRedirect
};

let loading = null;

/**
 * Trae los ids de app desde el servidor (KINORA_*_CLIENT_ID) y rellena lo que
 * falte. Así un deploy solo necesita el .env del backend, sin variables VITE_*.
 */
export function loadAuthConfig() {
  loading ||= fetch('/api/auth/config', { credentials: 'same-origin', cache: 'no-store' })
    .then(res => (res.ok ? res.json() : null))
    .then(data => {
      if (!data?.ok) return;
      AUTH_CONFIG.googleClientId = AUTH_CONFIG.googleClientId || clean(data.google_client_id);
      AUTH_CONFIG.discordClientId = AUTH_CONFIG.discordClientId || clean(data.discord_client_id);
    })
    .catch(() => {});
  return loading;
}

export const AUTH_PROVIDERS = Object.freeze({
  google: {
    label: 'Google',
    configured: Boolean(AUTH_CONFIG.googleClientId)
  },
  discord: {
    label: 'Discord',
    configured: Boolean(AUTH_CONFIG.discordClientId)
  }
});
