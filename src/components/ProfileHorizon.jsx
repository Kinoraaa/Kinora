import { useEffect, useRef } from 'react';

export default function ProfileHorizon() {
  const host = useRef(null);

  useEffect(() => {
    const element = host.current;
    let mounted = true;
    let destroy;
    import('../lib/profile-effects/horizon/mount.js').then(({ mountHorizon }) => {
      if (!mounted) return;
      const book = element.parentElement;
      destroy = mountHorizon(element, book.querySelector('.profile__horizon-plant'), book.querySelector('.profile__horizon-clear'));
    }).catch(() => {});
    return () => {
      mounted = false;
      destroy?.();
    };
  }, []);

  return <div className="profile__effect-background profile__horizon" ref={host} aria-hidden="true" />;
}
