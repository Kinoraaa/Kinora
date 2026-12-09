import { PSALM_91 } from '../lib/psalm91';
import './Psalm91.css';

/**
 * Salmo 91 completo detrás de cada reproductor. Va como primer hijo del
 * contenedor, así el video (que viene después) siempre queda encima; es
 * invisible y no recibe clics. No sustituye al versículo aleatorio.
 */
export default function Psalm91() {
  return (
    <div className="psalm91" aria-hidden="true" data-psalm="91">
      <p className="psalm91__ref">Salmos 91</p>
      {PSALM_91.map((text, index) => (
        <p key={index}><sup>{index + 1}</sup> {text}</p>
      ))}
    </div>
  );
}
