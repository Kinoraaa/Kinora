// Foto y nombre de una persona en el panel de chats.
import { useEffect, useState } from 'react';
import { nameClass, nameStyle } from '../lib/profile';

export function Avatar({ person, size = 34, online = false }) {
  const [broken, setBroken] = useState(false);
  useEffect(() => setBroken(false), [person?.avatar]);
  return (
    <span className="fp-avatar" style={{ width: size, height: size }} aria-hidden="true">
      {person?.avatar && !broken ? (
        <img src={person.avatar} alt="" referrerPolicy="no-referrer" loading="lazy" onError={() => setBroken(true)} />
      ) : (
        <b>{String(person?.name || 'K').slice(0, 1).toUpperCase()}</b>
      )}
      {online ? <i className="fp-avatar__online" /> : null}
    </span>
  );
}

export function PersonName({ person }) {
  return (
    <strong className={`fp-name ${nameClass(person?.badge)}`} style={nameStyle(person?.font)}>
      {person?.name || 'Kinora'}
    </strong>
  );
}
