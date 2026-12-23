import { useEffect, useRef, useState } from 'react';
import { Eye, ScanLine } from 'lucide-react';
import { useT } from '../i18n';
import { useTvMode } from '../lib/tvMode';

export const DECRYPT_GREEN = '#00ff41';

/**
 * Decrypt Reveal: cubre todo el perfil (las dos páginas) con una terminal cifrada;
 * el cursor descifra lo que tiene debajo.
 */
export default function ProfileDecrypt({ asciiColor, glowColor, handle = '' }) {
  const t = useT();
  const { lite } = useTvMode();
  const canvas = useRef(null);
  const effect = useRef(null);
  const [ready, setReady] = useState(false);
  const [revealed, setRevealed] = useState(() => lite || window.matchMedia(
    '(hover: none), (prefers-reduced-motion: reduce)'
  ).matches);
  const color = asciiColor || DECRYPT_GREEN;
  const cursorGlow = glowColor || DECRYPT_GREEN;
  const options = useRef({ color, cursorGlow, revealed, handle });

  useEffect(() => {
    options.current = { color, cursorGlow, revealed, handle };
    effect.current?.setOptions(options.current);
  }, [color, cursorGlow, revealed, handle]);

  useEffect(() => {
    const element = canvas.current;
    let mounted = true;
    import('../lib/profile-effects/decrypt/canvas2d.js').then(({ mountDecryptReveal }) => {
      if (!mounted) return;
      effect.current = mountDecryptReveal(element, options.current);
      setReady(Boolean(effect.current));
    }).catch(() => {});
    return () => {
      mounted = false;
      effect.current?.destroy();
      effect.current = null;
    };
  }, []);

  const label = t(revealed ? 'profile.showDecryptAscii' : 'profile.revealDecrypt');
  return (
    <>
      {ready ? (
        <button
          type="button"
          className="profile__decrypt-toggle"
          aria-label={label}
          title={label}
          onClick={() => setRevealed(value => !value)}
        >
          {revealed ? <ScanLine size={15} /> : <Eye size={15} />}
        </button>
      ) : null}
      <canvas ref={canvas} className="profile__decrypt" aria-hidden="true" />
    </>
  );
}
