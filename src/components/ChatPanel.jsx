import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Check,
  Copy,
  Headphones,
  Link2,
  Loader2,
  Lock,
  LogIn,
  LogOut,
  Mic,
  MicOff,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Send,
  Settings2,
  Smile,
  Users,
  VolumeX,
  X
} from 'lucide-react';
import { useAuth } from '../lib/auth';
import { e2eeSupported, keyFragment, newRoomKey, roomKey, saveRoomKey, seal, unseal } from '../lib/e2ee';
import { useI18n } from '../i18n';
import {
  ChatClient,
  VoiceMesh,
  chatSession,
  createShare,
  hideIpEnabled,
  listMics,
  loadIce,
  resetChatSession,
  saveMicId,
  savedMicId,
  setHideIp
} from '../lib/chat';
import { isTvDevice } from '../lib/tvDevice';
import { createWatchParty, formatClock, otherEpisode, targetPosition, withSkew } from '../lib/watchParty';
import GifPicker, { GifImage, useGifsEnabled } from './GifPicker';
import { nameClass, nameStyle } from '../lib/profile';
import { reactionBody, readReaction, withReactions } from '../lib/roomReactions';
import './ChatPanel.css';

/* Por sala y pestaña: al recargar se respeta lo elegido; una sala nueva empieza sincronizada. */
const followKey = room => `kinora:room-follow:${room}`;
const savedFollow = room => {
  try {
    return sessionStorage.getItem(followKey(room)) !== '0';
  } catch {
    return true;
  }
};

const QUICK_REACTIONS = ['❤️', '😂', '😮', '😢', '😡', '👍', '🔥', '🍿'];
const EMOJIS = [
  '😀', '😂', '🥲', '😍', '😎', '🤔', '😴', '🥳', '😭', '😡', '👍', '👎',
  '👏', '🙌', '🔥', '💙', '💀', '🎉', '⚽', '🏀', '🍿', '🎬', '📺', '🎧',
  '☕', '🍺', '🚀', '✨', '❤️', '💔', '😱', '🤯', '🤝', '👀', '🫡', '🙏',
  '💪', '🕹️', '🎮', '🥇', '🏆', '🤣', '😅', '🙃', '😇', '🤫', '🤡', '💯'
];

const COPY = {
  es: {
    title: 'Chat de la sala',
    voiceTitle: 'Chat de voz',
    createVoice: 'Crear chat de voz',
    createVoiceHint: 'Máximo 2 salas por persona · 7 personas por sala',
    voiceEmpty: 'Todavía no hay salas de voz. Crea una y comparte el enlace.',
    join: 'Unirse',
    joined: 'Conectado',
    leave: 'Salir',
    mute: 'Silenciar',
    unmute: 'Activar micrófono',
    deafen: 'Silenciar audio',
    shareRoom: 'Crear sala con amigos',
    closeRoom: 'Cerrar sala',
    closeAsk: '¿Cerrar la sala?',
    closeNote: 'Se borra el enlace y la sala de voz para todos.',
    closeNoteGate: 'Se oculta el panel; el enlace que compartiste sigue sirviendo.',
    leaveRoom: 'Salir de la sala',
    leaveAsk: '¿Salir de la sala?',
    leaveNote: 'Si queda alguien, el mando del video pasa a la siguiente persona y puedes volver con el mismo enlace o código.',
    leaveConfirm: 'Sí, salir',
    closeConfirm: 'Sí, cerrar',
    cancel: 'Cancelar',
    shareHint: 'El enlace guarda este canal: todos ven lo mismo, sincronizado.',
    copied: 'Enlace copiado',
    copy: 'Copiar enlace',
    partyYou: 'Tú controlas la reproducción',
    partyHost: '{name} controla la reproducción',
    partySomeone: 'El host de la sala',
    partyJoin: 'Unirme',
    partySync: 'Ponerme al día',
    partyPaused: 'En pausa',
    partyHint: 'Dale play y todos te siguen.',
    partyEpisode: 'T{s} E{e}',
    follow: 'Sincronizar con la sala',
    followOff: 'Ves por tu cuenta: nadie mueve tu video.',
    online: '{n} en línea',
    placeholder: 'Escribe un mensaje…',
    send: 'Enviar',
    loginTitle: 'Inicia sesión para chatear',
    loginText: 'El chat de texto y voz es solo para cuentas de Kinora.',
    google: 'Continuar con Google',
    discord: 'Continuar con Discord',
    connecting: 'Conectando…',
    offline: 'Sin conexión. Reintentando…',
    expire: 'los mensajes se borran solos',
    e2e: 'Cifrado de extremo a extremo',
    e2eHint: 'Solo quienes tienen el enlace completo pueden leer los mensajes y unirse a la voz. Ni Kinora puede leerlos.',
    e2eMissing: 'Abre el enlace de invitación completo para leer y escribir en este chat cifrado.',
    locked: 'Mensaje cifrado que no se pudo abrir',
    listenOnly: 'Solo escuchas: activa el micrófono para hablar',
    enableMic: 'Activar micrófono',
    micPick: 'Micrófono',
    micSystem: 'Predeterminado del sistema',
    micHint: 'Pulsa «Activar micrófono» y acepta el permiso del navegador.',
    hideIp: 'Ocultar mi IP',
    react: 'Reaccionar',
    gifSearch: 'Buscar GIFs',
    gifEmpty: 'No hay GIFs para esa búsqueda.',
    gifError: 'No se pudieron cargar los GIFs.',
    hideIpHint: 'La voz pasa por un relay y nadie de la sala ve tu IP. Se aplica al volver a entrar a la voz.',
    micMeter: 'Tu micrófono',
    errors: {
      mic_denied: 'Permiso de micrófono denegado. Actívalo en el navegador para hablar.',
      mic_failed: 'No se pudo abrir el micrófono.',
      mic_notfound: 'No hay ningún micrófono conectado en este dispositivo.',
      mic_busy: 'Otra aplicación está usando el micrófono. Ciérrala y reintenta.',
      insecure: 'El micrófono solo funciona con HTTPS. Abre la página segura.',
      unsupported: 'Este navegador no soporta llamadas de voz.',
      voice_limit: 'Ya tienes 2 salas de voz en este canal.',
      voice_full: 'Esa sala ya tiene 7 personas.',
      slow_down: 'Ve más despacio, estás enviando muy rápido.',
      room_full: 'No caben más salas de voz en este canal.',
      session_failed: 'No se pudo abrir el chat. Vuelve a iniciar sesión.',
      auth: 'La sesión del chat venció. Recarga para reconectar.',
      share_failed: 'No se pudo crear el enlace de la sala.',
      peer_failed: 'Un participante no pudo conectarse.',
      no_voice: 'Esa sala ya no existe.',
      empty: 'Escribe algo antes de enviar.',
      muted: 'El creador del evento te silenció por un rato.',
      banned: 'El creador del evento te sacó: ya no puedes entrar a este chat.',
      kicked: 'Saliste del evento. Puedes volver a entrar con el enlace.',
      slow_mode: 'Modo lento activo en el evento: espera unos segundos.',
      e2e_required: 'Este chat es cifrado: abre el enlace de invitación completo.',
      event_ended: 'El creador finalizó el evento: el chat y su enlace ya no existen.',
      server: 'Algo falló en el chat. Inténtalo otra vez.'
    }
  },
  en: {
    title: 'Room chat',
    voiceTitle: 'Voice chat',
    createVoice: 'Create voice chat',
    createVoiceHint: 'Max 2 rooms per person · 7 people per room',
    voiceEmpty: 'No voice rooms yet. Create one and share the link.',
    join: 'Join',
    joined: 'Connected',
    leave: 'Leave',
    mute: 'Mute',
    unmute: 'Unmute',
    deafen: 'Deafen',
    shareRoom: 'Create room with friends',
    closeRoom: 'Close room',
    closeAsk: 'Close the room?',
    closeNote: 'The link and the voice room are deleted for everyone.',
    closeNoteGate: 'The panel hides; the link you shared keeps working.',
    leaveRoom: 'Leave room',
    leaveAsk: 'Leave the room?',
    leaveNote: 'If someone stays, video control passes to the next person and you can come back with the same link or code.',
    leaveConfirm: 'Yes, leave',
    closeConfirm: 'Yes, close',
    cancel: 'Cancel',
    shareHint: 'The link saves this channel: everyone watches the same, in sync.',
    copied: 'Link copied',
    copy: 'Copy link',
    partyYou: 'You control playback',
    partyHost: '{name} controls playback',
    partySomeone: 'The room host',
    partyJoin: 'Join in',
    partySync: 'Catch up',
    partyPaused: 'Paused',
    partyHint: 'Press play and everyone follows you.',
    partyEpisode: 'S{s} E{e}',
    follow: 'Sync with the room',
    followOff: 'You watch on your own: nobody moves your video.',
    online: '{n} online',
    placeholder: 'Write a message…',
    send: 'Send',
    loginTitle: 'Sign in to chat',
    loginText: 'Text and voice chat is for Kinora accounts only.',
    google: 'Continue with Google',
    discord: 'Continue with Discord',
    connecting: 'Connecting…',
    offline: 'Offline. Retrying…',
    expire: 'messages delete themselves',
    e2e: 'End-to-end encrypted',
    e2eHint: 'Only people with the full link can read messages and join voice. Not even Kinora can read them.',
    e2eMissing: 'Open the full invite link to read and write in this encrypted chat.',
    locked: 'Encrypted message that could not be opened',
    listenOnly: 'Listening only: turn on the microphone to talk',
    enableMic: 'Turn on microphone',
    micPick: 'Microphone',
    micSystem: 'System default',
    micHint: 'Tap “Turn on microphone” and accept the browser prompt.',
    hideIp: 'Hide my IP',
    react: 'React',
    gifSearch: 'Search GIFs',
    gifEmpty: 'No GIFs for that search.',
    gifError: "Couldn't load GIFs.",
    hideIpHint: 'Voice goes through a relay so nobody in the room sees your IP. Applies when you rejoin voice.',
    micMeter: 'Your microphone',
    errors: {
      mic_denied: 'Microphone permission denied. Allow it in your browser to talk.',
      mic_failed: 'The microphone could not be opened.',
      mic_notfound: 'No microphone is connected on this device.',
      mic_busy: 'Another app is using the microphone. Close it and try again.',
      insecure: 'The microphone only works over HTTPS. Open the secure page.',
      unsupported: 'This browser does not support voice calls.',
      voice_limit: 'You already have 2 voice rooms in this channel.',
      voice_full: 'That room already has 7 people.',
      slow_down: 'Slow down, you are sending too fast.',
      room_full: 'No more voice rooms fit in this channel.',
      session_failed: 'The chat could not open. Sign in again.',
      auth: 'The chat session expired. Reload to reconnect.',
      share_failed: 'The room link could not be created.',
      peer_failed: 'A participant could not connect.',
      no_voice: 'That room no longer exists.',
      empty: 'Write something before sending.',
      muted: 'The event creator muted you for a while.',
      banned: 'The event creator removed you from this chat.',
      kicked: 'You left the event. You can rejoin with the link.',
      slow_mode: 'Slow mode is on: wait a few seconds.',
      e2e_required: 'This chat is encrypted: open the full invite link.',
      event_ended: 'The creator ended the event: this chat and its link are gone.',
      server: 'Something failed in the chat. Try again.'
    }
  }
};

const avatarInitials = name =>
  String(name || 'K')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map(part => part.charAt(0))
    .join('')
    .toUpperCase() || 'K';

/** Foto de perfil del login; si falla, iniciales sobre el azul de Kinora. */
function Avatar({ user, size = 26, speaking = false, muted = false }) {
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    setBroken(false);
  }, [user?.avatar]);

  return (
    <span
      className={`chatpanel__avatar${speaking ? ' is-speaking' : ''}${muted ? ' is-muted' : ''}`}
      style={{ width: size, height: size, fontSize: Math.max(9, Math.round(size * 0.38)) }}
      title={user?.name || ''}
    >
      {user?.avatar && !broken ? (
        <img src={user.avatar} alt="" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
      ) : (
        <span aria-hidden="true">{avatarInitials(user?.name)}</span>
      )}
      {muted ? <i className="chatpanel__mic-off" aria-hidden="true"><MicOff size={9} /></i> : null}
    </span>
  );
}

function clockOf(ts) {
  try {
    return new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export default function ChatPanel({
  room,
  kind = 'tv',
  refId = '',
  title = '',
  base = '',
  compact = false,
  showShare = true,
  gate = false,
  gateTarget = null,
  onClose = null,
  ownSession = '',
  watching = '',
  onEpisode = null
}) {
  const { user, busy, signInWithGoogle, signInWithDiscord } = useAuth();
  const { locale, t } = useI18n();
  const copy = COPY[locale?.startsWith('pt') ? 'es' : locale] || COPY.en;

  const [status, setStatus] = useState('idle');
  const [messages, setMessages] = useState([]);
  const [reactingTo, setReactingTo] = useState(0);
  const [voices, setVoices] = useState([]);
  const [online, setOnline] = useState(0);
  const [limits, setLimits] = useState({ voiceRooms: 2, voiceMembers: 7, textTtl: 3600, maxText: 400 });
  const [you, setYou] = useState(null);
  const [draft, setDraft] = useState('');
  const [emojiOpen, setEmojiOpen] = useState(false);
  const [gifOpen, setGifOpen] = useState(false);
  const gifsEnabled = useGifsEnabled();
  const [voiceId, setVoiceId] = useState('');
  const [levels, setLevels] = useState({});
  const [muted, setMuted] = useState(false);
  const [listenOnly, setListenOnly] = useState(false);
  const [selfLevel, setSelfLevel] = useState(0);
  const [mics, setMics] = useState([]);
  const [hideIp, setHideIpState] = useState(hideIpEnabled);
  const [relayReady, setRelayReady] = useState(false);
  const [micId, setMicId] = useState(() => savedMicId());
  const [micOpen, setMicOpen] = useState(false);
  const [error, setError] = useState('');
  const [busyVoice, setBusyVoice] = useState(false);
  const [share, setShare] = useState(null);
  const [joinedRoom, setJoinedRoom] = useState('');
  const [copied, setCopied] = useState(false);
  const [sessionError, setSessionError] = useState('');
  const [confirmClose, setConfirmClose] = useState(false);
  const [opening, setOpening] = useState(false);

  /* Reloj de la sala: el host manda play, pausa y minuto. */
  const [party, setParty] = useState(null);
  const [partyHost, setPartyHost] = useState(false);
  const [partyClock, setPartyClock] = useState(0);
  const [partyStuck, setPartyStuck] = useState(false);
  const [creator, setCreator] = useState(false);
  const [follow, setFollow] = useState(() => savedFollow(room));

  const socketRef = useRef(null);
  const meshRef = useRef(null);
  const logRef = useRef(null);
  const draftRef = useRef(null);
  const codeRef = useRef('');
  const voiceIdRef = useRef('');
  const watchRef = useRef(null);
  const followRef = useRef(follow);
  const onEpisodeRef = useRef(onEpisode);
  onEpisodeRef.current = onEpisode;
  const watchingRef = useRef(watching);
  const youRef = useRef(null);
  const keyRef = useRef('');
  const [e2e, setE2e] = useState('off');
  // El dueño finalizó el evento: el compositor desaparece con el enlace.
  const [ended, setEnded] = useState(false);

  /* En directo (TV) no se toca el reloj: cada quien va en el borde del HLS. */
  const syncable = kind !== 'tv';

  useEffect(() => {
    voiceIdRef.current = voiceId;
  }, [voiceId]);

  useEffect(() => {
    youRef.current = you;
  }, [you]);

  const shareCode = useMemo(() => {
    if (typeof window === 'undefined') return '';
    try {
      return new URLSearchParams(window.location.search).get('chat') || '';
    } catch {
      return '';
    }
  }, []);

  /* En TV el chat nace plegado: primero se crea la sala con amigos. */
  const [openGate, setOpenGate] = useState(() => !gate || Boolean(shareCode));
  const gatePanelId = useId();
  const gatePanelRef = useRef(null);
  const gateButtonRef = useRef(null);
  const focusOnOpen = useRef(false);

  useEffect(() => {
    if (!openGate || !focusOnOpen.current) return;
    focusOnOpen.current = false;
    gatePanelRef.current?.focus();
  }, [openGate]);

  const tError = code => copy.errors[code] || copy.errors.server;

  /*
   * Con clave, todo mensaje debe venir sellado y con el mismo autor dentro y
   * fuera del sobre; si no, el servidor podría inventarlo o reatribuirlo.
   */
  const openMessage = async message => {
    const key = keyRef.current;
    if (!key) return message;
    const inner = await unseal(key, message?.text);
    if (!inner || typeof inner.t !== 'string' || (inner.u && inner.u !== message.uid)) {
      return { ...message, text: '', locked: true };
    }
    return { ...message, text: inner.t.slice(0, 1000), gif: typeof inner.g === 'string' ? inner.g : '', reaction: readReaction(inner) };
  };

  /* ── Conexión ───────────────────────────────────────────────────── */
  useEffect(() => {
    if (!user?.name || (gate && !openGate)) {
      setStatus('idle');
      return undefined;
    }

    let disposed = false;
    codeRef.current = shareCode || codeRef.current;

    followRef.current = savedFollow(room);
    setFollow(followRef.current);
    setCreator(false);
    const party = createWatchParty({
      send: payload => socketRef.current?.send(payload),
      // En un televisor cambiar la velocidad corta el sonido: ahí solo se corrige saltando.
      nudge: !isTvDevice(),
      onEpisode: next => onEpisodeRef.current?.(next),
      onBlocked: () => setPartyStuck(true),
      onChange: next => setParty(current => (next ? { ...current, ...next } : current))
    });
    party.setItem(watchingRef.current);
    party.setFollow(followRef.current);
    watchRef.current = party;

    const mesh = new VoiceMesh({
      // En salas cifradas el SDP (con las huellas DTLS) va sellado: el servidor
      // no puede meterse en medio de la llamada cambiando la señalización.
      send: payload => {
        const key = keyRef.current;
        if (payload?.t !== 'signal' || !key) return socketRef.current?.send(payload);
        seal(key, payload.data).then(data => socketRef.current?.send({ ...payload, data: { e: data } }));
        return true;
      },
      onPeers: () => {},
      onLevel: next => setLevels(current => ({ ...current, ...next })),
      onSelfLevel: level => setSelfLevel(level),
      onMic: () => {
        setListenOnly(false);
        setError('');
      },
      onError: code => setError(tError(code))
    });
    meshRef.current = mesh;

    (async () => {
      try {
        const token = await chatSession(user);
        if (disposed) return;
        setSessionError('');
        const socket = new ChatClient({
          token,
          room,
          code: codeRef.current,
          watch: followRef.current,
          own: ownSession,
          onStatus: next => !disposed && setStatus(next),
          onEvent: data => {
            if (disposed) return;
            if (data.t === 'ready') {
              setYou(data.you);
              youRef.current = data.you;
              if (data.limits) setLimits(data.limits);
              socket.send({ t: 'join', room, code: codeRef.current });
              return;
            }
            if (data.t === 'joined') {
              if (data.you) youRef.current = data.you;
              const joinedRoom = String(data.room || '');
              setJoinedRoom(joinedRoom);
              keyRef.current = joinedRoom.startsWith('sala:') ? roomKey(joinedRoom.slice(5)) : '';
              setE2e(joinedRoom.startsWith('sala:') ? (keyRef.current ? 'on' : 'missing') : 'off');
              Promise.all((data.messages || []).map(openMessage)).then(list => !disposed && setMessages(list));
              setVoices(data.voices || []);
              setOnline(data.online || 0);
              if (data.limits) setLimits(data.limits);
              if (data.you) setYou(data.you);
              setPartyHost(Boolean(data.isHost));
              setParty(withSkew(data.playback) || null);
              setCreator(Boolean(data.isCreator));
              if (syncable) party.start(data.playback || null, Boolean(data.isHost));
              return;
            }
            if (data.t === 'room_closed') {
              setEnded(true);
              setError(tError('event_ended'));
              window.dispatchEvent(new CustomEvent('kinora:room-closed', { detail: { reason: data.reason || '' } }));
              return;
            }
            if (data.t === 'playback' && data.state) {
              const mine = Boolean(youRef.current && data.state.host === youRef.current.uid);
              setParty(withSkew(data.state));
              setPartyHost(mine);
              if (syncable) {
                party.setHost(mine);
                party.apply(data.state);
              }
              return;
            }
            if (data.t === 'msg' && data.m) {
              openMessage(data.m).then(m => {
                if (!disposed) setMessages(current => [...current.filter(x => x.id !== m.id), m].slice(-200));
              });
              return;
            }
            if (data.t === 'presence') {
              setOnline(Number(data.n) || 0);
              return;
            }
            if (data.t === 'voice' && data.channel) {
              if (data.channel.id === voiceIdRef.current) mesh.keep(data.channel.members);
              setVoices(current => {
                const rest = current.filter(v => v.id !== data.channel.id);
                return [...rest, data.channel];
              });
              return;
            }
            if (data.t === 'voice.gone') {
              setVoices(current => current.filter(v => v.id !== data.id));
              if (voiceIdRef.current === data.id) {
                mesh.stop();
                setVoiceId('');
                setListenOnly(false);
              }
              return;
            }
            if (data.t === 'voice.created' || data.t === 'voice.peers') {
              if (data.channel) {
                setVoices(current => [...current.filter(v => v.id !== data.channel.id), data.channel]);
              }
              setVoiceId(data.channel?.id || '');
              setBusyVoice(false);
              mesh.start(data.peers || [], { deviceId: savedMicId() }).then(result => {
                if (!result.ok) {
                  setError(tError(result.error));
                  socket.send({ t: 'voice.leave' });
                  setVoiceId('');
                  return;
                }
                setListenOnly(Boolean(result.listenOnly));
                // Con el permiso ya dado las etiquetas de los micrófonos
                // existen: es el momento de llenar la lista.
                listMics().then(setMics);
              });
              return;
            }
            if (data.t === 'voice.left') {
              mesh.stop();
              setVoiceId('');
              setListenOnly(false);
              setLevels({});
              setSelfLevel(0);
              setMicOpen(false);
              return;
            }
            if (data.t === 'signal' && data.from) {
              const key = keyRef.current;
              if (!key) {
                mesh.handleSignal(data.from, data.data);
                return;
              }
              // Con clave solo se acepta señalización sellada por alguien de la sala.
              unseal(key, data.data?.e).then(inner => inner && !disposed && mesh.handleSignal(data.from, inner));
              return;
            }
            if (data.t === 'error') {
              setError(tError(data.error));
              setBusyVoice(false);
            }
          }
        });
        socketRef.current = socket;
        socket.connect();
      } catch (err) {
        if (disposed) return;
        setSessionError(err?.message === 'login_required' ? 'login_required' : 'session_failed');
      }
    })();

    return () => {
      disposed = true;
      mesh.stop();
      meshRef.current = null;
      party.stop();
      watchRef.current = null;
      socketRef.current?.close();
      socketRef.current = null;
      setVoiceId('');
    };
    // El socket se rehace solo si cambia la sala o la cuenta.
  }, [user?.name, user?.id, user?.avatar, room, shareCode, gate, openGate]);

  useEffect(() => {
    watchingRef.current = watching;
    watchRef.current?.setItem(watching);
  }, [watching]);

  const changeFollow = on => {
    followRef.current = on;
    setFollow(on);
    setPartyStuck(false);
    try {
      sessionStorage.setItem(followKey(room), on ? '1' : '0');
    } catch {
      /* sin almacenamiento dura hasta recargar */
    }
    socketRef.current?.setWatch(on);
    watchRef.current?.setFollow(on);
  };

  /* ── Vencimiento de mensajes (sin tocar el servidor) ─────────────── */
  useEffect(() => {
    const timer = window.setInterval(() => {
      const now = Date.now() / 1000;
      setMessages(current => (current.some(m => m.exp <= now) ? current.filter(m => m.exp > now) : current));
    }, 2000);
    return () => window.clearInterval(timer);
  }, []);

  /* ── Reloj visible de la sala (segundo del host) ─────────────────── */
  useEffect(() => {
    if (!party) {
      setPartyClock(0);
      return undefined;
    }
    const update = () => {
      const next = targetPosition(party);
      setPartyClock(next == null ? 0 : next);
    };
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [party]);

  // Las reacciones llegan como mensajes sellados: se juntan con el suyo.
  const shown = useMemo(() => withReactions(messages, you?.uid).slice(-80), [messages, you?.uid]);

  /* ── Autoscroll ──────────────────────────────────────────────────── */
  useEffect(() => {
    const node = logRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [shown.length]);

  const send = useCallback(() => {
    const text = draft.trim();
    if (!text) {
      setError(copy.errors.empty);
      return;
    }
    const key = keyRef.current;
    if (e2e === 'missing') {
      setError(copy.errors.e2e_required);
      return;
    }
    const deliver = body => {
      if (socketRef.current?.send({ t: 'say', text: body })) {
        setDraft('');
        setEmojiOpen(false);
        setError('');
      }
    };
    if (key) seal(key, { t: text, u: youRef.current?.uid || '' }).then(deliver);
    else deliver(text);
  }, [draft, e2e, copy.errors.empty, copy.errors.e2e_required]);

  // Los GIF solo viajan dentro del sobre cifrado: el servidor ni ve cuál es.
  const sendGif = useCallback(
    id => {
      const key = keyRef.current;
      setGifOpen(false);
      if (!key) return;
      seal(key, { t: '', g: id, u: youRef.current?.uid || '' }).then(body => {
        if (socketRef.current?.send({ t: 'say', text: body })) setError('');
      });
    },
    []
  );

  const react = (message, emoji) => {
    const key = keyRef.current;
    setReactingTo(0);
    if (!key) return;
    const on = !message.reactions?.some(item => item.e === emoji && item.me);
    seal(key, { t: '', u: youRef.current?.uid || '', r: reactionBody(message.id, emoji, on) }).then(body => socketRef.current?.send({ t: 'say', text: body }));
  };

  const addEmoji = emoji => {
    setDraft(current => `${current}${emoji}`);
    setEmojiOpen(false);
    draftRef.current?.focus();
  };

  const createVoice = useCallback(() => {
    // Al crear otra sala se cambia de una: la malla vieja no puede quedarse viva.
    if (voiceId) {
      meshRef.current?.stop();
      setMuted(false);
      setLevels({});
    }
    if (!socketRef.current?.send({ t: 'voice.create', name: user?.name ? `Sala de ${user.name}` : '' })) return;
    setBusyVoice(true);
    setError('');
  }, [user?.name, voiceId]);

  const joinVoice = useCallback(
    id => {
      if (voiceId === id) {
        socketRef.current?.send({ t: 'voice.leave' });
        return;
      }
      // Cambiar de sala sin cerrar la malla dejaría conexiones viejas vivas.
      if (voiceId && voiceId !== id) {
        meshRef.current?.stop();
        setMuted(false);
        setLevels({});
      }
      if (!socketRef.current?.send({ t: 'voice.join', id })) return;
      setBusyVoice(true);
      setError('');
    },
    [voiceId]
  );

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    meshRef.current?.setMuted(next);
    socketRef.current?.send({ t: 'voice.state', muted: next });
  };

  /* Sin micrófono se entra igual a escuchar; este botón lo vuelve a pedir. */
  const retryMic = async () => {
    const result = await meshRef.current?.enableMic(micId);
    if (result?.ok) {
      setListenOnly(false);
      setError('');
      listMics().then(setMics);
      return;
    }
    setError(tError(result?.error || 'mic_failed'));
  };

  const pickMic = async deviceId => {
    setMicOpen(false);
    setMicId(deviceId);
    saveMicId(deviceId);
    const result = await meshRef.current?.setDevice(deviceId);
    if (!result?.ok) {
      setError(tError(result?.error || 'mic_failed'));
      return;
    }
    setListenOnly(false);
    setError('');
    listMics().then(setMics);
  };

  useEffect(() => {
    if (!voiceId) return undefined;
    let alive = true;
    listMics().then(next => alive && setMics(next));
    const devices = navigator.mediaDevices;
    const refresh = () => listMics().then(next => alive && setMics(next));
    devices?.addEventListener?.('devicechange', refresh);
    return () => {
      alive = false;
      devices?.removeEventListener?.('devicechange', refresh);
    };
  }, [voiceId]);

  const copyInvite = async url => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2200);
    } catch {
      /* sin portapapeles: el enlace queda visible para copiarlo a mano */
    }
  };

  const onShare = async () => {
    try {
      // Cada sala con amigos es un canal propio y cifrado («sala:<id>»), no el
      // chat público del canal: antes los amigos caían en el chat de todos.
      let target = String(room || '');
      let rid = target.startsWith('sala:') ? target.slice(5) : '';
      if (!rid) {
        if (!e2eeSupported()) throw new Error('insecure');
        const bytes = window.crypto.getRandomValues(new Uint8Array(10));
        rid = Array.from(bytes, b => 'abcdefghijklmnopqrstuvwxyz0123456789'[b % 36]).join('');
        target = `sala:${rid}`;
        saveRoomKey(rid, newRoomKey());
      }
      const data = await createShare({
        room: target,
        kind,
        ref: refId || title,
        base: base || (typeof window !== 'undefined' ? window.location.pathname : '')
      });
      const url = `${window.location.origin}${data.base || base || window.location.pathname}${String(data.base || base || '').includes('?') ? '&' : '?'}chat=${data.code}${keyFragment(rid)}`;
      if (target !== room) {
        codeRef.current = data.code;
        socketRef.current?.send({ t: 'join', room: target, code: data.code });
      }
      setShare({ code: data.code, url });
      await copyInvite(url);
      return true;
    } catch (err) {
      setError(tError(err?.message || 'share_failed'));
      return false;
    }
  };

  /* Crear la sala y desplegar el panel completo sin recargar. */
  const openRoom = async () => {
    setError('');
    setOpening(true);
    try {
      if (shareCode || await onShare()) {
        focusOnOpen.current = true;
        setOpenGate(true);
      }
    } finally {
      setOpening(false);
    }
  };

  // La sala va por otro capítulo de la serie que el que está puesto aquí.
  const elsewhere = partyHost ? null : otherEpisode(party?.item, watching);

  /* El navegador exige un clic para arrancar el vídeo con sonido. */
  const catchUp = () => {
    setPartyStuck(false);
    watchRef.current?.kick();
  };

  const closeGate = () => {
    setOpenGate(false);
    setError('');
    gateButtonRef.current?.focus();
  };

  const closeRoom = () => {
    setConfirmClose(false);
    socketRef.current?.send({ t: 'voice.leave' });
    meshRef.current?.stop();
    setVoiceId('');
    setListenOnly(false);
    if (onClose) onClose();
    else closeGate();
  };

  const myVoices = useMemo(
    () => (you ? voices.filter(v => v.owner === you.uid).length : 0),
    [voices, you]
  );
  const activeVoice = useMemo(() => voices.find(v => v.id === voiceId) || null, [voices, voiceId]);
  const canCreate = Boolean(you) && myVoices < limits.voiceRooms && !busyVoice;
  const canClose = Boolean(onClose) || gate;

  const gateTrigger = gateTarget ? createPortal(
    <>
      <button
        type="button"
        ref={gateButtonRef}
        className="btn btn--info tv__room-button"
        aria-expanded={openGate}
        aria-controls={openGate ? gatePanelId : undefined}
        onClick={() => {
          if (!openGate) openRoom();
          else if (!user?.name || sessionError) closeGate();
          else {
            setConfirmClose(true);
            gatePanelRef.current?.focus();
          }
        }}
        disabled={opening}
      >
        {opening ? <Loader2 size={15} className="chatpanel__spin" aria-hidden="true" /> : <Users size={15} aria-hidden="true" />}
        {t('room.withFriends')}
      </button>
      {!openGate && error ? <p className="tv__room-error" role="alert">{error}</p> : null}
    </>,
    gateTarget
  ) : null;

  const renderPanel = panel => gate ? (
    <>
      {gateTrigger}
      <div className="chatpanel__dock" id={gatePanelId} ref={gatePanelRef} tabIndex={-1}>{panel}</div>
    </>
  ) : panel;

  if (gate && !openGate) return gateTrigger;

  /* ── Sin sesión ──────────────────────────────────────────────────── */
  if (!user?.name) {
    return renderPanel(
      <aside className={`chatpanel${compact ? ' chatpanel--compact' : ''}`}>
        <header className="chatpanel__head">
          <span className="chatpanel__eyebrow">{title || copy.title}</span>
          <h3>{copy.title}</h3>
        </header>
        <div className="chatpanel__gate">
          <span className="chatpanel__gate-icon" aria-hidden="true">
            <LogIn size={18} />
          </span>
          <strong>{copy.loginTitle}</strong>
          <p>{copy.loginText}</p>
          <div className="chatpanel__gate-actions">
            <button
              type="button"
              className="chatpanel__btn chatpanel__btn--primary"
              onClick={() => signInWithGoogle?.().catch(() => {})}
              disabled={Boolean(busy)}
            >
              {busy === 'google' ? <Loader2 size={14} className="chatpanel__spin" /> : null}
              {copy.google}
            </button>
            <button
              type="button"
              className="chatpanel__btn"
              onClick={() => signInWithDiscord?.().catch(() => {})}
              disabled={Boolean(busy)}
            >
              {busy === 'discord' ? <Loader2 size={14} className="chatpanel__spin" /> : null}
              {copy.discord}
            </button>
          </div>
        </div>
      </aside>
    );
  }

  if (sessionError) {
    return renderPanel(
      <aside className="chatpanel">
        <header className="chatpanel__head">
          <span className="chatpanel__eyebrow">{title || copy.title}</span>
          <h3>{copy.title}</h3>
        </header>
        <div className="chatpanel__gate">
          <strong>{copy.loginTitle}</strong>
          <p>{tError('session_failed')}</p>
          <button
            type="button"
            className="chatpanel__btn chatpanel__btn--primary"
            onClick={() => {
              resetChatSession();
              setSessionError('');
              window.location.reload();
            }}
          >
            {copy.loginTitle}
          </button>
        </div>
      </aside>
    );
  }

  const inviteKey = gate && joinedRoom.startsWith('sala:') ? keyFragment(joinedRoom.slice(5)) : '';
  const inviteUrl = share?.url || (shareCode && inviteKey
    ? `${window.location.origin}${base}?chat=${encodeURIComponent(shareCode)}${inviteKey}`
    : '');
  return renderPanel(
    <aside
      className={`chatpanel${compact ? ' chatpanel--compact' : ''}${gate ? ' chatpanel--reveal' : ''}`}
      aria-label={copy.title}
    >
      <header className="chatpanel__head">
        <div className="chatpanel__head-text">
          <span className="chatpanel__eyebrow">{title || copy.title}</span>
          <h3>{copy.title}</h3>
          {e2e !== 'off' ? (
            <span className={`chatpanel__e2e${e2e === 'missing' ? ' is-missing' : ''}`} title={copy.e2eHint}>
              <Lock size={11} />
              {e2e === 'on' ? copy.e2e : copy.e2eMissing}
            </span>
          ) : null}
        </div>
        <div className="chatpanel__head-meta">
          <span className={`chatpanel__dot chatpanel__dot--${status}`} aria-hidden="true" />
          <span>{status === 'online' ? copy.online.replace('{n}', online) : status === 'connecting' ? copy.connecting : copy.offline}</span>
        </div>
        {canClose ? (
          <div className="chatpanel__closebox">
            <button
              type="button"
              className="chatpanel__close"
              onClick={() => setConfirmClose(true)}
              title={gate ? copy.closeRoom : copy.leaveRoom}
              aria-label={gate ? copy.closeRoom : copy.leaveRoom}
            >
              <LogOut size={14} />
            </button>
            {confirmClose ? (
              <div className="chatpanel__confirm" role="dialog" aria-label={gate ? copy.closeRoom : copy.leaveRoom}>
                <strong>{gate ? copy.closeAsk : copy.leaveAsk}</strong>
                <p>{gate ? copy.closeNoteGate : copy.leaveNote}</p>
                <div className="chatpanel__confirm-actions">
                  <button type="button" className="chatpanel__btn" onClick={() => setConfirmClose(false)}>
                    {copy.cancel}
                  </button>
                  <button type="button" className="chatpanel__btn chatpanel__btn--danger" onClick={closeRoom}>
                    {gate ? copy.closeConfirm : copy.leaveConfirm}
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        ) : null}
      </header>

      {syncable ? (
        <div className={`chatpanel__party${partyHost ? ' is-host' : ''}`} aria-live="off">
          <span className="chatpanel__party-dot" aria-hidden="true">
            {party?.playing ? (
              <Play size={11} fill="currentColor" strokeWidth={0} />
            ) : (
              <Pause size={11} fill="currentColor" strokeWidth={0} />
            )}
          </span>
          <div className="chatpanel__party-copy">
            <strong>
              {partyHost
                ? copy.partyYou
                : copy.partyHost.replace('{name}', party?.hostName || copy.partySomeone)}
            </strong>
            <em>
              {formatClock(partyClock)}
              {party && !party.playing ? ` · ${copy.partyPaused}` : ''}
              {partyHost && !party ? ` · ${copy.partyHint}` : ''}
              {elsewhere ? ` · ${copy.partyEpisode.replace('{s}', elsewhere.season).replace('{e}', elsewhere.episode)}` : ''}
            </em>
          </div>
          {!partyHost && party && follow ? (
            <button
              type="button"
              className={`chatpanel__party-btn${partyStuck ? ' is-alert' : ''}`}
              onClick={catchUp}
              title={partyStuck ? copy.partyJoin : copy.partySync}
            >
              <RefreshCw size={12} />
            </button>
          ) : null}
        </div>
      ) : null}
      {syncable && joinedRoom.startsWith('sala:') && !creator ? (
        <label className="chatpanel__follow">
          <span>
            {copy.follow}
            {follow ? null : <em>{copy.followOff}</em>}
          </span>
          <input type="checkbox" role="switch" checked={follow} onChange={event => changeFollow(event.target.checked)} />
        </label>
      ) : null}

      <div className="chatpanel__voice">
        <div className="chatpanel__voice-head">
          <span>
            <Headphones size={13} /> {copy.voiceTitle}
          </span>
          <em>
            {myVoices}/{limits.voiceRooms}
          </em>
        </div>

        <button
          type="button"
          className="chatpanel__create"
          onClick={createVoice}
          disabled={!canCreate}
          title={copy.createVoiceHint}
        >
          {busyVoice && !voiceId ? <Loader2 size={14} className="chatpanel__spin" /> : <Plus size={14} />}
          {copy.createVoice}
        </button>

        {voices.length === 0 ? (
          <p className="chatpanel__hint">{copy.voiceEmpty}</p>
        ) : (
          <ul className="chatpanel__vrooms">
            {voices.map(voice => {
              const mine = voice.id === voiceId;
              return (
                <li key={voice.id} className={`chatpanel__vroom${mine ? ' is-mine' : ''}`}>
                  <div className="chatpanel__vroom-main">
                    <button
                      type="button"
                      className="chatpanel__vroom-name"
                      onClick={() => joinVoice(voice.id)}
                      title={mine ? copy.leave : copy.join}
                    >
                      <Users size={12} />
                      <span>{voice.name}</span>
                      <em>
                        {voice.count}/{limits.voiceMembers}
                      </em>
                    </button>
                    <div className="chatpanel__vmembers">
                      {voice.members.slice(0, limits.voiceMembers).map(member => (
                        <Avatar
                          key={member.id}
                          user={member}
                          size={22}
                          speaking={Boolean(levels[member.id] > 0.18)}
                          muted={member.muted}
                        />
                      ))}
                    </div>
                  </div>
                  {mine ? (
                    <div className="chatpanel__vactions">
                      <button
                        type="button"
                        className={`chatpanel__icon${muted ? ' is-off' : ''}`}
                        onClick={toggleMute}
                        title={muted ? copy.unmute : copy.mute}
                      >
                        {muted ? <MicOff size={13} /> : <Mic size={13} />}
                      </button>
                      <button type="button" className="chatpanel__icon" onClick={() => joinVoice(voice.id)} title={copy.leave}>
                        <X size={13} />
                      </button>
                    </div>
                  ) : (
                    <button type="button" className="chatpanel__join" onClick={() => joinVoice(voice.id)}>
                      {copy.join}
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {activeVoice ? (
          <p className="chatpanel__active">
            <VolumeX size={12} /> {copy.joined} · {activeVoice.count}/{limits.voiceMembers}
            {listenOnly ? <em className="chatpanel__listen">{copy.listenOnly}</em> : null}
          </p>
        ) : null}

        {activeVoice ? (
          <div className="chatpanel__micbar">
            {listenOnly ? (
              <button type="button" className="chatpanel__micretry" onClick={retryMic}>
                <Mic size={12} />
                {copy.enableMic}
              </button>
            ) : (
              <span className={`chatpanel__meter${muted ? ' is-off' : ''}`} title={copy.micMeter}>
                <i style={{ transform: `scaleX(${muted ? 0 : Math.min(1, selfLevel * 1.8)})` }} />
              </span>
            )}
            <button
              type="button"
              className={`chatpanel__micpick${micOpen ? ' is-open' : ''}`}
              aria-expanded={micOpen}
              title={copy.micPick}
              onClick={() => {
                setMicOpen(open => !open);
                listMics().then(setMics);
                loadIce().then(ice => setRelayReady(ice.relay));
              }}
            >
              <Settings2 size={12} />
              {copy.micPick}
            </button>
            {micOpen ? (
              <div className="chatpanel__miclist" role="dialog" aria-label={copy.micPick}>
                <button
                  type="button"
                  className={!micId ? 'is-active' : ''}
                  onClick={() => pickMic('')}
                >
                  {copy.micSystem}
                </button>
                {mics.map(mic => (
                  <button
                    key={mic.id}
                    type="button"
                    className={micId === mic.id ? 'is-active' : ''}
                    onClick={() => pickMic(mic.id)}
                  >
                    {mic.label}
                  </button>
                ))}
                {mics.length ? null : <p>{copy.micHint}</p>}
                {relayReady ? (
                  <label className="chatpanel__hideip" title={copy.hideIpHint}>
                    <input
                      type="checkbox"
                      checked={hideIp}
                      onChange={event => {
                        setHideIp(event.target.checked);
                        setHideIpState(event.target.checked);
                      }}
                    />
                    <span>
                      {copy.hideIp}
                      <small>{copy.hideIpHint}</small>
                    </span>
                  </label>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

        {showShare && (!gate || inviteUrl) ? (
          <div className="chatpanel__sharebox">
            <button type="button" className="chatpanel__share" onClick={gate && inviteUrl ? () => copyInvite(inviteUrl) : onShare}>
              {copied ? <Check size={13} /> : <Link2 size={13} />}
              {copied ? copy.copied : gate ? copy.copy : copy.shareRoom}
            </button>
            {inviteUrl ? <code className="chatpanel__sharelink">{inviteUrl}</code> : <p className="chatpanel__hint">{copy.shareHint}</p>}
          </div>
        ) : null}
      </div>

      <div className="chatpanel__log" ref={logRef} role="log" aria-live="polite">
        {shown.length === 0 ? (
          <p className="chatpanel__empty">{copy.expire}</p>
        ) : (
          shown.map(message => {
            const remaining = Math.max(0, message.exp - Date.now() / 1000);
            const fading = remaining < 15;
            return (
              <div
                key={message.id}
                className={`chatpanel__msg${message.uid === you?.uid ? ' is-mine' : ''}`}
                style={fading ? { opacity: Math.max(0.35, remaining / 15) } : undefined}
              >
                <Avatar user={message} size={24} />
                <div className="chatpanel__msg-body">
                  <div className="chatpanel__msg-head">
                    <strong className={nameClass(message.badge)} style={nameStyle(message.font)}>{message.name}</strong>
                    <span>{clockOf(message.ts)}</span>
                    {e2e === 'on' && !message.locked ? (
                      <button type="button" className="chatpanel__react" aria-expanded={reactingTo === message.id} aria-label={copy.react} title={copy.react}
                        onClick={() => setReactingTo(current => (current === message.id ? 0 : message.id))}>
                        <Smile size={13} />
                      </button>
                    ) : null}
                  </div>
                  {message.locked ? (
                    <p className="chatpanel__locked">{copy.locked}</p>
                  ) : (
                    <>
                      {message.text ? <p>{message.text}</p> : null}
                      {message.gif ? <GifImage id={message.gif} className="chatpanel__gif" /> : null}
                    </>
                  )}
                  {message.reactions || reactingTo === message.id ? (
                    <div className="chatpanel__reactions">
                      {(message.reactions || []).map(({ e, n, me }) => (
                        <button key={e} type="button" className={me ? 'is-mine' : undefined} aria-pressed={me} onClick={() => react(message, e)}>
                          {e}{n > 1 ? <b>{n}</b> : null}
                        </button>
                      ))}
                      {reactingTo === message.id
                        ? QUICK_REACTIONS.filter(e => !message.reactions?.some(item => item.e === e)).map(e => (
                            <button key={e} type="button" className="is-option" onClick={() => react(message, e)}>{e}</button>
                          ))
                        : null}
                    </div>
                  ) : null}
                </div>
              </div>
            );
          })
        )}
      </div>

      {error ? (
        <p className="chatpanel__error" role="alert">
          {error}
          <button type="button" onClick={() => setError('')} aria-label="close">
            <X size={11} />
          </button>
        </p>
      ) : null}

      {ended ? (
        <p className="chatpanel__ended">{copy.errors.event_ended}</p>
      ) : (
      <footer className="chatpanel__composer">
        {emojiOpen ? (
          <div className="chatpanel__emojis" role="dialog" aria-label="emoji">
            {EMOJIS.map(emoji => (
              <button key={emoji} type="button" onClick={() => addEmoji(emoji)}>
                {emoji}
              </button>
            ))}
          </div>
        ) : null}
        <button
          type="button"
          className="chatpanel__icon"
          onClick={() => setEmojiOpen(open => !open)}
          aria-label="emoji"
          title="emoji"
        >
          <Smile size={16} />
        </button>
        {gifsEnabled && e2e === 'on' ? (
          <span className="chatpanel__gifwrap">
            <button
              type="button"
              className="chatpanel__icon chatpanel__gifbtn"
              onClick={() => setGifOpen(open => !open)}
              aria-label="GIF"
              title="GIF"
            >
              GIF
            </button>
            {gifOpen ? (
              <GifPicker
                lang={locale}
                labels={{ search: copy.gifSearch, empty: copy.gifEmpty, error: copy.gifError }}
                onClose={() => setGifOpen(false)}
                onPick={sendGif}
              />
            ) : null}
          </span>
        ) : null}
        <input
          ref={draftRef}
          type="text"
          value={draft}
          maxLength={limits.maxText}
          placeholder={status === 'online' ? copy.placeholder : copy.connecting}
          onChange={event => setDraft(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              send();
            }
            if (event.key === 'Escape') setEmojiOpen(false);
          }}
          aria-label={copy.placeholder}
        />
        <button
          type="button"
          className="chatpanel__send"
          onClick={send}
          disabled={status !== 'online' || !draft.trim()}
          aria-label={copy.send}
          title={copy.send}
        >
          <Send size={15} />
        </button>
      </footer>
      )}
    </aside>
  );
}
