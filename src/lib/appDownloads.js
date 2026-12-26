export const APP_PLATFORMS = ['desktop', 'android', 'tv'];
export const APP_DOWNLOADS_OPEN = 'kinora:app-downloads';
export const APP_RELEASE_PUBLISHED = 'kinora:app-release-published';
export const ADMIN_DOWNLOADS_PATH = '/api/admin/app-downloads';

// Enlace para compartir: /descarga en español y /download en los demás idiomas.
const DOWNLOAD_PATHS = new Set(['descarga', 'descargas', 'download', 'downloads']);
export const isDownloadsPath = pathname => DOWNLOAD_PATHS.has(String(pathname || '').replace(/^\/+|\/+$/g, '').toLowerCase());
export const downloadsPath = locale => (String(locale).startsWith('es') ? '/descarga' : '/download');

export function openAppDownloads() {
  window.dispatchEvent(new Event(APP_DOWNLOADS_OPEN));
}

export async function requestDownloads(path, options = {}) {
  const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', ...options });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data?.ok) {
    throw Object.assign(new Error(data?.error || 'unavailable'), { entry: data?.entry });
  }
  return data;
}
