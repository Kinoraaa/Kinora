// Actualización de la app, con la misma ficha firmada que usan las de Windows y Android (desktop/publicar.py --webos).
// Un televisor LG sin root no deja que una app se instale a sí misma: lo hace Homebrew Channel, a través de
// bin/kinora-update. Aquí se decide si hay algo nuevo y si es nuestro.
'use strict';
var kinoraUpdate = (() => {
  const SHEET = 'https://app.kinora.com.co/kinora-webos.json';
  const HOST = 'co.com.kinora.update';
  const RETRY = 24 * 3600 * 1000;
  const bytes = text => Uint8Array.from(atob(text), one => one.charCodeAt(0));
  const parts = version => version.split('.').map(Number);
  const mine = () => chrome.runtime.getManifest().version;

  function newer(version, than = mine()) {
    const [a, b] = [parts(version), parts(than)];
    const at = a.findIndex((number, i) => number !== b[i]);
    return at >= 0 && a[at] > b[at];
  }

  /** Lo que dice la ficha, o null si la firma o algún dato no cuadran. */
  async function read({ datos, firma }) {
    const rsa = { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' };
    const key = await crypto.subtle.importKey('jwk', KINORA_KEY, rsa, false, ['verify']);
    if (!await crypto.subtle.verify(rsa, key, bytes(firma), new TextEncoder().encode(datos))) return null;
    const { tipo, version, archivo, sha256 } = JSON.parse(datos);
    const good = tipo === 'webos' && /^\d{1,3}\.\d{1,2}\.\d{1,2}$/.test(version) && /^[0-9a-f]{64}$/.test(sha256)
      && archivo === `Kinora-LG-${version}.ipk`;
    return good ? { version, sha256 } : null;
  }

  async function check() {
    const answer = await fetch(SHEET, { cache: 'no-store', credentials: 'omit', signal: AbortSignal.timeout(15000) });
    if (!answer.ok) return;
    const found = await read(await answer.json());
    if (found && newer(found.version)) await chrome.storage.local.set({ kinoraUpdate: found });
    else await chrome.storage.local.remove('kinoraUpdate');
  }

  /** La versión que toca instalar ahora; como mucho un intento al día por versión. */
  async function pending() {
    const { kinoraUpdate: found, kinoraTried: tried } = await chrome.storage.local.get(['kinoraUpdate', 'kinoraTried']);
    if (!found || !newer(found.version)) return null;
    return tried?.version === found.version && Date.now() - tried.at < RETRY ? null : found.version;
  }

  /** true si Homebrew Channel empezó a instalarla. */
  async function install() {
    const { kinoraUpdate: found } = await chrome.storage.local.get('kinoraUpdate');
    if (!found) return false;
    await chrome.storage.local.set({ kinoraTried: { version: found.version, at: Date.now() } });
    // Largo fijo (84 bytes): el programa que lo recibe es un script de shell. Ver app/update.sh.
    const answer = await chrome.runtime.sendNativeMessage(HOST, { k: found.sha256 + found.version.padEnd(12, '_') });
    return answer?.ok === 1;
  }

  return { newer, read, check, pending, install };
})();
