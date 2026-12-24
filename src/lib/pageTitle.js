/**
 * Ficha que el servidor dejó escrita en el HTML (`_render_index` en server.py).
 *
 * Sirve cuando la búsqueda del título falla: Google ejecuta la página, pero
 * robots.txt le veda /api/. Sin esto la ficha acababa en /buscar, que lleva
 * noindex, y Google la descartaba.
 */
export function embeddedTitle(slug, doc = globalThis.document) {
  try {
    const { slug: own, ...item } = JSON.parse(doc.getElementById('kinora-page-title').textContent);
    return own === slug && item.id && item.title ? item : null;
  } catch {
    return null;
  }
}
