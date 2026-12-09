import { useEffect, useMemo, useRef, useState } from 'react';
import { adDocument, useMediaQuery } from '../lib/ads';
import './Ads.css';

/**
 * Una creatividad de Adsterra dentro de su propio documento.
 *
 * El tag usa `atOptions` y `document.write`, así que dos copias en la misma
 * página se pisan y una queda en blanco. Al aislarlas cada hueco se rellena
 * por su cuenta.
 *
 * Además vigila el documento: si la red no entrega nada en `fillTimeout`
 * avisa con `onStatus('empty')` para que el contenedor se retire en vez de
 * dejar una ficha vacía a la vista.
 */
export default function AdFrame({
  creative,
  media = '',
  label = 'Publicidad',
  fillTimeout = 9000,
  onStatus,
}) {
  const matches = useMediaQuery(media);
  const frameRef = useRef(null);
  const statusRef = useRef(onStatus);
  const [status, setStatus] = useState('pending');
  statusRef.current = onStatus;

  const active = Boolean(creative?.key) && (!media || matches);
  const doc = useMemo(() => (creative?.key ? adDocument(creative) : ''), [creative]);

  useEffect(() => {
    if (!active) return undefined;
    const frame = frameRef.current;
    if (!frame) return undefined;

    let alive = true;
    let timer = 0;
    const started = Date.now();

    const check = () => {
      if (!alive) return;
      let painted = false;
      try {
        const inner = frame.contentDocument;
        const node = inner?.querySelector('body iframe, body ins, body img');
        const rect = node?.getBoundingClientRect();
        painted = Boolean(rect && rect.width > 20 && rect.height > 10);
      } catch {
        painted = false;
      }

      if (painted) {
        setStatus('filled');
        statusRef.current?.('filled');
        return;
      }
      if (Date.now() - started > fillTimeout) {
        setStatus('empty');
        statusRef.current?.('empty');
        return;
      }
      timer = window.setTimeout(check, 600);
    };

    timer = window.setTimeout(check, 900);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [active, doc, fillTimeout]);

  if (!active || status === 'empty') return null;

  return (
    <div
      className={`adunit${status === 'filled' ? ' is-filled' : ''}`}
      style={
        creative ? { '--ad-ratio': creative.width / creative.height, maxWidth: `${creative.width}px` } : undefined
      }
      data-ad="true"
    >
      <iframe ref={frameRef} title={label} srcDoc={doc} scrolling="no" loading="lazy" />
    </div>
  );
}
