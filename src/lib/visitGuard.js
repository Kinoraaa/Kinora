// El catálogo exige la cookie de visita que el servidor pone al cargar la página
// y que va ligada a la red. Si el usuario cambia de red (wifi → datos), la API
// responde 403 "visit_required": recargar la página emite una cookie nueva.
// Como mucho una recarga cada 5 minutos, para no entrar en bucle.

const KEY = 'kinora.visitReload';
const MIN_GAP_MS = 5 * 60 * 1000;

function webOnlyApi(input) {
  try {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    return url.origin === location.origin && url.pathname.startsWith('/api/');
  } catch {
    return false;
  }
}

/** Recarga para obtener un pase nuevo; false si ya se intentó hace poco. */
export function renewVisit() {
  const last = Number(sessionStorage.getItem(KEY) || 0);
  if (Date.now() - last < MIN_GAP_MS) return false;
  sessionStorage.setItem(KEY, String(Date.now()));
  location.reload();
  return true;
}

export function installVisitGuard() {
  const original = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const res = await original(input, init);
    if (res.status === 403 && webOnlyApi(input)) {
      res.clone().json().then(body => {
        if (body?.error === 'visit_required') renewVisit();
      }).catch(() => {});
    }
    return res;
  };
}
