import { useEffect, useRef } from 'react';
import { thermalPalettes } from '../lib/profile-effects/thermal/palettes';

export default function ProfileThermal({ palette, paused }) {
  const host = useRef(null);
  const thermal = useRef(null);
  const options = useRef({ palette, paused });
  const preset = thermalPalettes.find(item => item.id === palette) ?? thermalPalettes[0];

  useEffect(() => {
    options.current = { palette, paused };
    thermal.current?.setOptions(options.current);
  }, [palette, paused]);

  useEffect(() => {
    const element = host.current;
    let mounted = true;
    import('../lib/profile-effects/thermal/canvas2d.js').then(({ mountThermalCard }) => {
      if (mounted) thermal.current = mountThermalCard(element, options.current);
    }).catch(() => {});
    return () => {
      mounted = false;
      thermal.current?.destroy();
      thermal.current = null;
    };
  }, []);

  return (
    <div
      ref={host}
      className="profile__effect-background profile__thermal"
      aria-hidden="true"
      style={{ '--thermal-base': preset.base, '--thermal-swatch': preset.swatch }}
    >
      <canvas className="profile__thermal-surface" />
      <canvas className="profile__thermal-rim" />
    </div>
  );
}
