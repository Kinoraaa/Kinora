import { lazy, Suspense, useEffect, useState } from 'react';
import { useAuth } from '../lib/auth';
import { resetMine } from '../lib/profile';

const ProfilePanel = lazy(() => import('./ProfilePanel'));

/** Abre el perfil desde cualquier sitio con el evento `kinora:profile`. */
export default function ProfileHost({ onOpenTitle }) {
  const [target, setTarget] = useState(null);
  const { user } = useAuth();
  useEffect(() => {
    resetMine();
  }, [user?.id]);
  useEffect(() => {
    const open = event => {
      const detail = event.detail || {};
      if (detail.me || detail.username) setTarget({ ...detail });
    };
    window.addEventListener('kinora:profile', open);
    return () => window.removeEventListener('kinora:profile', open);
  }, []);
  if (!target) return null;
  return (
    <Suspense fallback={null}>
      <ProfilePanel target={target} onClose={() => setTarget(null)} onOpenTitle={onOpenTitle} />
    </Suspense>
  );
}
