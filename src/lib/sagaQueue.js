// Qué saga se está siguiendo y cómo se reparte su lista. Sin datos de títulos: el reproductor
// lo carga siempre y los datos (sagas.js) solo cuando hacen falta.
import { useEffect, useMemo, useState } from 'react';

// Última saga abierta: un título puede estar en varias (Deadpool y Wolverine) o en varias continuidades.
let trail = {};
export const rememberSaga = next => { trail = next; };
export const sagaTrail = () => trail;

/** Lista de la saga a la que pertenece un título, respetando la vista desde la que se llegó. */
export function queueFor({ sagas, id, trail: seen = {}, visible, entriesOf, filtered }) {
  const homes = sagas.filter(saga => saga.tracks.some(track => track.ids.includes(id)));
  const saga = homes.find(entry => entry.slug === seen.slug) || homes[0];
  if (!saga) return null;
  const known = saga.slug === seen.slug ? seen : {};
  const order = known.order === 'chronological' ? 'chronological' : 'release';
  const holds = track => track.ids.includes(id);
  // El orden de la historia solo tiene sentido dentro de una continuidad.
  const track = saga.tracks.find(entry => entry.key === known.track && holds(entry))
    || (order === 'chronological' ? saga.tracks.find(holds) : null);
  const ids = visible(track ? track.ids : [...new Set(saga.tracks.flatMap(entry => entry.ids))]);
  const all = entriesOf(saga, ids, order);
  const some = known.filter ? filtered(saga, all, known.filter) : all;
  const entries = some.some(entry => entry.id === id) ? some : all;
  const index = entries.findIndex(entry => entry.id === id);
  return index < 0 || entries.length < 2 ? null : { slug: saga.slug, order, track: track?.key || '', entries, index };
}

const LEAD = 5;
const WITH_AD = 3;
const TRIO = 3;

/** Reparte la galería en bloques que llenan siempre la fila; lo que sobra va en uno a su medida. */
export function sagaBlocks(items, ads = true) {
  const shapes = [['lead', LEAD], ads ? ['ad', WITH_AD] : ['trio', TRIO], ['mirror', LEAD], ['trio', TRIO]];
  const blocks = [];
  for (let at = 0, turn = 0; at < items.length; turn += 1) {
    const [shape, size] = shapes[turn % shapes.length];
    const group = items.slice(at, at + size);
    blocks.push(group.length === size ? { shape, items: group } : { shape: 'rest', items: group });
    at += size;
  }
  return blocks;
}

let loaded = null;

/** Saga del título que se reproduce, o null. Cambiar el orden se recuerda para el siguiente. */
export function useSagaQueue(item, { parental, locale }) {
  const [lib, setLib] = useState(loaded);
  const [seen, setSeen] = useState(sagaTrail);
  useEffect(() => {
    if (lib) return undefined;
    let alive = true;
    import('./sagas').then(module => {
      loaded = module;
      if (alive) setLib(module);
    }).catch(() => {}); // sin la lista el reproductor sigue igual
    return () => { alive = false; };
  }, [lib]);
  const id = Number(item?.id);
  const media = item?.media || (item?.kind === 'movie' ? 'movie' : 'tv');
  const queue = useMemo(
    () => (lib && id ? lib.sagaQueue({ id, media, trail: seen, parental, locale }) : null),
    [lib, id, media, seen, parental, locale]
  );
  const setOrder = order => {
    const next = { ...(seen.slug === queue.slug ? seen : {}), slug: queue.slug, order };
    rememberSaga(next);
    setSeen(next);
  };
  return { queue, setOrder };
}
