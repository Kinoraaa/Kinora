import { useCallback, useRef } from 'react';
import StreamPlayer from './StreamPlayer';

/**
 * Adaptador para el reproductor.
 *
 * WatchView define `onReResolve` inline, así que cada render del padre (al
 * marcar "Mi lista", descargar o abrir "Ver con amigos") crea una función
 * nueva. StreamPlayer la tiene en las dependencias de su efecto de carga y
 * vuelve a ejecutarlo: destruye HLS, limpia el <video> y reinicia la posición.
 *
 * Aquí se conserva una identidad estable y siempre se invoca la última
 * versión del callback, sin tocar el resto de props del reproductor.
 */
export default function StableStreamPlayer({ onReResolve, ...props }) {
  const latest = useRef(onReResolve);
  latest.current = onReResolve;

  const stable = useCallback((...args) => latest.current?.(...args), []);

  return <StreamPlayer {...props} onReResolve={onReResolve ? stable : null} />;
}
