// El permiso de un enlace dura 5 minutos sin estrenar: lo buscado antes se tira un poco antes.
const AHEAD_MS = 4 * 60_000;
const SEARCH_TIMEOUT = 45_000;

/**
 * «Buscar otro proveedor» por adelantado: al abrir el panel ya se busca, y el botón
 * recoge esa misma búsqueda en vez de empezar otra. `key` dice para qué fuente vale.
 */
export function createNextSource(now = Date.now) {
  let ahead = null;

  function drop() {
    clearTimeout(ahead?.timer);
    ahead?.controller.abort();
    ahead = null;
  }

  function start(key, search) {
    drop();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), SEARCH_TIMEOUT);
    const entry = { key, at: now(), controller, timer, result: null };
    entry.result = Promise.resolve()
      .then(() => search(controller.signal))
      .catch(() => null)
      .finally(() => clearTimeout(timer));
    ahead = entry;
    return entry;
  }

  const ready = key => (ahead && ahead.key === key && now() - ahead.at < AHEAD_MS ? ahead : null);

  return {
    prepare(key, search) {
      if (key && !ready(key)) start(key, search);
    },
    /** Lo encontrado, o null. Cada búsqueda se entrega una sola vez. */
    async take(key, search) {
      const entry = ready(key) || start(key, search);
      const data = await entry.result;
      if (ahead === entry) ahead = null;
      return data;
    },
    drop,
  };
}
