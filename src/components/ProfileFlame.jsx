import { useEffect, useRef } from 'react';

export default function ProfileFlame({ color, paused }) {
  const host = useRef(null);
  const flame = useRef(null);
  const options = useRef({ color, paused });

  useEffect(() => {
    options.current = { color, paused };
    flame.current?.setOptions(options.current);
  }, [color, paused]);

  useEffect(() => {
    const element = host.current;
    let mounted = true;
    import('../lib/profile-effects/flame-wrap/mount.js').then(({ mountCanvasFlame }) => {
      if (mounted) flame.current = mountCanvasFlame(element, options.current);
    }).catch(() => {});
    return () => {
      mounted = false;
      flame.current?.destroy();
      flame.current = null;
    };
  }, []);

  return <div ref={host} className="profile__flame" style={{ '--flame-color': color }} aria-hidden="true" />;
}
