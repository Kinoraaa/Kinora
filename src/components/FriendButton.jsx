import { useEffect, useState } from 'react';
import { Clock, Loader2, MessageCircle, UserCheck, UserPlus } from 'lucide-react';
import { useT } from '../i18n';
import { openFriends, respondRequest, sendFriendRequest, cancelRequest } from '../lib/social';

/** Botón de amistad del perfil de otra persona (añadir, pendiente, aceptar, chatear). */
export default function FriendButton({ username, relation, onOpenChat }) {
  const t = useT();
  const [state, setState] = useState(relation || { status: 'none' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => setState(relation || { status: 'none' }), [relation]);

  if (!username || state.status === 'self') return null;

  const run = async fn => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const data = await fn();
      setState(data.status ? { status: data.status, key: data.key, request: data.request } : { status: 'none' });
    } catch (caught) {
      const text = t(`friends.errors.${caught?.code || 'generic'}`);
      setError(text.startsWith('friends.errors.') ? t('friends.errors.generic') : text);
    } finally {
      setBusy(false);
    }
  };

  let icon = <UserPlus size={14} />;
  let label = t('friends.addFriend');
  let action = () => run(() => sendFriendRequest(username));
  let variant = '';
  if (state.status === 'friends') {
    icon = <MessageCircle size={14} />;
    label = t('friends.message');
    action = () => {
      onOpenChat?.();
      openFriends({ chat: state.key });
    };
    variant = ' profile__btn--friend';
  } else if (state.status === 'sent') {
    icon = <Clock size={14} />;
    label = t('friends.requestSent');
    // Volver a pulsar cancela la solicitud.
    action = () => state.request && run(() => cancelRequest(state.request));
    variant = ' profile__btn--pending';
  } else if (state.status === 'received') {
    icon = <UserCheck size={14} />;
    label = t('friends.acceptRequest');
    action = () => run(() => respondRequest(state.request, true));
  }

  return (
    <span className="profile__friend">
      <button
        type="button"
        className={`profile__btn profile__btn--ghost${variant}`}
        onClick={action}
        disabled={busy}
        title={state.status === 'sent' ? t('friends.cancel') : label}
      >
        {busy ? <Loader2 size={14} className="profile__spin" /> : icon}
        {label}
      </button>
      {error ? <em className="profile__friend-error" role="alert">{error}</em> : null}
    </span>
  );
}
