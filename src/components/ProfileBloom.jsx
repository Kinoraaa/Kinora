import { useEffect, useRef } from 'react';
import { bloomPalettes } from '../lib/profile-effects/bloom/palettes';

export default function ProfileBloom({ palette, paused }) {
  const canvas = useRef(null);
  const bloom = useRef(null);
  const options = useRef({ palette, paused });
  const { colors } = bloomPalettes.find(item => item.id === palette) ?? bloomPalettes[0];

  useEffect(() => {
    options.current = { palette, paused };
    bloom.current?.setOptions(options.current);
  }, [palette, paused]);

  useEffect(() => {
    const element = canvas.current;
    let mounted = true;
    import('../lib/profile-effects/bloom/canvas2d.js').then(({ mountBloom }) => {
      if (mounted) bloom.current = mountBloom(element, options.current);
    }).catch(() => {});
    return () => {
      mounted = false;
      bloom.current?.destroy();
      bloom.current = null;
    };
  }, []);

  return (
    <div className="profile__effect-background profile__bloom" aria-hidden="true" style={{ '--bloom-core': colors[0], '--bloom-base': colors.at(-1) }}>
      <canvas className="profile__bloom-canvas" ref={canvas} />
    </div>
  );
}
