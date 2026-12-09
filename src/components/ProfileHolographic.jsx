import { useEffect, useRef } from 'react';
import { holographicFinishes } from '../lib/profile-effects/holographic/presets';

export default function ProfileHolographic({ finish }) {
  const host = useRef(null);
  const foil = useRef(null);
  const latestFinish = useRef(finish);
  const preset = holographicFinishes.find(item => item.id === finish) ?? holographicFinishes[0];

  useEffect(() => {
    latestFinish.current = finish;
    foil.current?.setFinish(finish);
  }, [finish]);

  useEffect(() => {
    const element = host.current;
    let mounted = true;
    import('../lib/profile-effects/holographic/canvas2d.js').then(({ mountHolographicCard }) => {
      if (mounted) foil.current = mountHolographicCard(element, latestFinish.current);
    }).catch(() => {});
    return () => {
      mounted = false;
      foil.current?.destroy();
      foil.current = null;
    };
  }, []);

  return (
    <div
      className="profile__effect-background profile__foil"
      ref={host}
      aria-hidden="true"
      style={{ '--foil-base': preset.base, '--foil-flare': preset.flare, '--foil-rim': preset.rim }}
    >
      <canvas />
    </div>
  );
}
