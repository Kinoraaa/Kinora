import { useEffect, useState } from 'react';
import { Copy, Check, KeyRound, Link2, Loader2, LogIn, Users, X } from 'lucide-react';
import { useT } from '../i18n';
import { rememberRoomSession } from '../lib/roomSession';
import {
  e2eeSupported,
  inviteLogin,
  keyFragment,
  newInviteCode,
  newRoomKey,
  normalizeInviteCode,
  saveRoomKey,
  sealInvite
} from '../lib/e2ee';
import './RoomModal.css';

async function createRoom(payload) {
  const q = new URLSearchParams();
  Object.entries(payload).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  });
  const res = await fetch(`/api/room/create?${q.toString()}`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.ok) {
    throw new Error(data.error || 'room_create_failed');
  }
  return data;
}

async function postJson(path, payload) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const data = await res.json().catch(() => ({}));
  return { res, data };
}

// El código se registra aparte del enlace; si falla, la sala sigue sirviendo por link.
async function registerInvite(room, key) {
  for (let i = 0; i < 3; i += 1) {
    const code = newInviteCode();
    try {
      const sealed = await sealInvite(code, room.room_id, key);
      if (!sealed) return '';
      const { res } = await postJson('/api/room/code', { id: room.room_id, s: room.token, ...sealed });
      if (res.ok) return code;
      if (res.status !== 409) return '';
    } catch {
      return '';
    }
  }
  return '';
}

export default function RoomModal({ open, onClose, item, season, episode, hostName = '' }) {
  const t = useT();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [room, setRoom] = useState(null);
  const [copied, setCopied] = useState(false);
  const [invite, setInvite] = useState('');
  const [codeCopied, setCodeCopied] = useState(false);
  const [joinCode, setJoinCode] = useState('');
  const [joining, setJoining] = useState(false);
  const [joinError, setJoinError] = useState('');
  const [nick, setNick] = useState(() => {
    try {
      return localStorage.getItem('kinora:room-nick') || '';
    } catch {
      return '';
    }
  });

  useEffect(() => {
    if (!open) {
      setRoom(null);
      setError('');
      setCopied(false);
      setLoading(false);
      setInvite('');
      setCodeCopied(false);
      setJoinCode('');
      setJoining(false);
      setJoinError('');
    }
  }, [open]);

  useEffect(() => {
    try {
      if (nick) localStorage.setItem('kinora:room-nick', nick.slice(0, 40));
    } catch {
      /* ignore */
    }
  }, [nick]);

  if (!open) return null;

  const shareUrl = room
    ? `${window.location.origin}${room.path || `/sala/${room.room_id}?e=${room.exp || ''}&s=${room.token}`}${keyFragment(room.room_id)}`
    : '';

  const onCreate = async () => {
    if (!item?.id) return;
    setLoading(true);
    setError('');
    try {
      const data = await createRoom({
        id: item.id,
        media: item.media === 'tv' ? 'tv' : 'movie',
        season: season || '',
        episode: episode || '',
        title: item.title || '',
        host: nick || hostName || '',
      });
      let code = '';
      if (data?.room_id && e2eeSupported()) {
        const key = newRoomKey();
        saveRoomKey(data.room_id, key);
        code = await registerInvite(data, key);
      }
      rememberRoomSession(data?.room_id, data?.session_id);
      setInvite(code);
      setRoom(data);
    } catch (err) {
      setError(err.message || 'error');
    } finally {
      setLoading(false);
    }
  };

  const onCopy = async () => {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* ignore */
    }
  };

  const onCopyCode = async () => {
    if (!invite) return;
    try {
      await navigator.clipboard.writeText(invite);
      setCodeCopied(true);
      setTimeout(() => setCodeCopied(false), 2000);
    } catch {
      /* ignore */
    }
  };

  const onJoinCode = async event => {
    event.preventDefault();
    if (joining) return;
    if (!normalizeInviteCode(joinCode)) {
      setJoinError('format');
      return;
    }
    if (!e2eeSupported()) {
      setJoinError('generic');
      return;
    }
    setJoining(true);
    setJoinError('');
    try {
      const login = await inviteLogin(joinCode);
      const { res, data } = await postJson('/api/room/join', { code: login.code, verifier: login.verifier });
      if (!res.ok || !data.ok) {
        setJoinError(data.error === 'locked' ? 'locked' : data.error === 'bad_code' ? 'bad' : 'generic');
        return;
      }
      const key = await login.open(data.room_id, data.blob);
      if (!key) {
        setJoinError('bad');
        return;
      }
      saveRoomKey(data.room_id, key);
      window.location.href = `${data.path}${keyFragment(data.room_id)}`;
    } catch {
      setJoinError('generic');
    } finally {
      setJoining(false);
    }
  };

  const onJoinOwn = () => {
    if (!shareUrl) return;
    window.location.href = shareUrl;
  };

  return (
    <div className="roommodal" role="dialog" aria-modal="true" aria-labelledby="roommodal-title">
      <button type="button" className="roommodal__backdrop" aria-label="close" onClick={onClose} />
      <div className="roommodal__card">
        <header className="roommodal__head">
          <div>
            <p className="roommodal__eyebrow">{t('room.private')}</p>
            <h2 id="roommodal-title">{t('room.title')}</h2>
          </div>
          <button type="button" className="roommodal__close" data-tv-close="" onClick={onClose} aria-label="close">
            <X size={18} />
          </button>
        </header>

        <p className="roommodal__lead">{t('room.lead')}</p>

        {!room ? (
          <>
            <label className="roommodal__field">
              <span>{t('room.nick')}</span>
              <input
                type="text"
                maxLength={40}
                value={nick}
                onChange={e => setNick(e.target.value)}
                placeholder={t('room.nickPlaceholder')}
              />
            </label>
            <p className="roommodal__hint">{t('room.hint')}</p>
            {error ? <p className="roommodal__error">{error}</p> : null}
            <button type="button" className="btn btn--play roommodal__cta" onClick={onCreate} disabled={loading || !item?.id}>
              {loading ? <Loader2 size={16} className="roommodal__spin" /> : <Users size={16} />}
              {loading ? t('room.creating') : t('room.create')}
            </button>

            <div className="roommodal__or">{t('room.orCode')}</div>
            <form className="roommodal__join" onSubmit={onJoinCode}>
              <input
                type="text"
                autoComplete="off"
                autoCapitalize="characters"
                spellCheck={false}
                maxLength={14}
                value={joinCode}
                onChange={e => {
                  setJoinCode(e.target.value.toUpperCase());
                  setJoinError('');
                }}
                placeholder="ABCDE-FGHJK"
                aria-label={t('room.codeLabel')}
              />
              <button type="submit" className="btn btn--ghost" disabled={joining || !joinCode.trim()}>
                {joining ? <Loader2 size={16} className="roommodal__spin" /> : <LogIn size={16} />}
                {joining ? t('room.joining') : t('room.join')}
              </button>
            </form>
            {joinError ? <p className="roommodal__error">{t(`room.codeErrors.${joinError}`)}</p> : null}
          </>
        ) : (
          <>
            <div className="roommodal__linkbox">
              <Link2 size={16} />
              <code>{shareUrl}</code>
            </div>
            <div className="roommodal__actions">
              <button type="button" className="btn btn--play" onClick={onCopy}>
                {copied ? <Check size={16} /> : <Copy size={16} />}
                {copied ? t('room.copied') : t('room.copy')}
              </button>
              <button type="button" className="btn btn--ghost" onClick={onJoinOwn}>
                {t('room.enter')}
              </button>
            </div>
            {invite ? (
              <>
                <div className="roommodal__code">
                  <div>
                    <span className="roommodal__code-label">
                      <KeyRound size={13} />
                      {t('room.codeLabel')}
                    </span>
                    <strong>{invite}</strong>
                  </div>
                  <button type="button" className="btn btn--ghost roommodal__code-copy" onClick={onCopyCode}>
                    {codeCopied ? <Check size={16} /> : <Copy size={16} />}
                    {codeCopied ? t('room.codeCopied') : t('room.codeCopy')}
                  </button>
                </div>
                <p className="roommodal__hint">{t('room.codeHint')}</p>
              </>
            ) : null}
            <p className="roommodal__meta">
              {t('room.expires', {
                min: Math.max(1, Math.round((room.expires_in || 7200) / 60)),
              })}
              {` · ${t('room.voiceReady')}`}
            </p>
          </>
        )}
      </div>
    </div>
  );
}
