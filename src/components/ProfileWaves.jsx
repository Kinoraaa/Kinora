import { useEffect, useRef } from 'react';

export const WAVE_PALETTES = ['aurora', 'ocean', 'sunset'];

export default function ProfileWaves({ palette, pulse, paused }) {
  const host = useRef(null);
  const wave = useRef(null);
  const options = useRef({ palette, paused });

  useEffect(() => {
    options.current = { palette, paused };
    wave.current?.setPalette(palette);
    wave.current?.setPaused(paused);
  }, [palette, paused]);

  useEffect(() => {
    wave.current?.play();
  }, [pulse]);

  useEffect(() => {
    const element = host.current;
    let mounted = true;
    import('../lib/profile-effects/waves/canvas2d.js').then(({ mountDistortionWave }) => {
      if (mounted) wave.current = mountDistortionWave(element, options.current.palette, options.current.paused);
    }).catch(() => {});
    return () => {
      mounted = false;
      wave.current?.destroy();
      wave.current = null;
    };
  }, []);

  return (
    <div ref={host} className="profile__waves" data-palette={palette} aria-hidden="true">
      <canvas className="profile__waves-glow" />
      <div className="profile__waves-surface">
        <canvas className="profile__waves-canvas" />
      </div>
    </div>
  );
}
