import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowLeft,
  Check,
  ChevronUp,
  Clock,
  Flag,
  Globe2,
  Loader2,
  Lock,
  MessageCircle,
  Minus,
  Reply,
  SendHorizontal,
  ShieldOff,
  SmilePlus,
  Smile,
  Trash2,
  UserMinus,
  UserPlus,
  X
} from 'lucide-react';
import { useAuth } from '../lib/auth';
import { useI18n, useT } from '../i18n';
import { openProfile } from '../lib/profile';
import { nameClass, nameStyle } from '../lib/profile';
import { useRelativeTime } from '../lib/relativeTime';
import {
  GLOBAL_CHAT,
  cancelRequest,
  chatGifUrl,
  deleteMessage,
  feedbackUnread,
  fetchMessages,
  markRead,
  muteAuthor,
  reactMessage,
  refreshSocial,
  removeFriend,
  reportMessage,
  respondRequest,
  sendFriendRequest,
  sendMessage,
  unreadTotal,
  useSocial,
  waitSocial
} from '../lib/social';
import { announceFeedbackChange, isTicketChat, setFeedbackStatus } from '../lib/feedback';
import EmojiPicker from './EmojiPicker';
import GifPicker, { useGifsEnabled } from './GifPicker';
import { Avatar, PersonName } from './ChatPerson';
import { FeedbackSide, KinoraAvatar, QuickReplies, StatusChip, TicketCard, TicketStatus } from './TicketChat';
import './FriendsPanel.css';

const DOCK_KEY = 'kinora:friends-dock-x';
const DOCK_WIDTH = 240;
const MAX_TEXT = 1000;
const sleep = ms => new Promise(resolve => window.setTimeout(resolve, ms));

function useErrorText() {
  const t = useT();
  return useCallback(
    caught => {
      const code = caught?.data?.reason || caught?.code || 'generic';
      const text = t(`friends.errors.${code}`);
      return text.startsWith('friends.errors.') ? t('friends.errors.generic') : text;
    },
    [t]
  );
}

/* ── Columna izquierda ─────────────────────────────────────────────── */

function AddFriend({ onDone }) {
  const t = useT();
  const errorText = useErrorText();
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState({ kind: '', text: '' });
  const inputRef = useRef(null);

  useEffect(() => inputRef.current?.focus(), []);

  const submit = async event => {
    event.preventDefault();
    const username = value.trim().replace(/^@/, '');
    if (!username || busy) return;
    setBusy(true);
    try {
      const data = await sendFriendRequest(username);
      setNote({
        kind: 'ok',
        text: t(data.status === 'friends' ? 'friends.nowFriends' : 'friends.sent', { username })
      });
      setValue('');
      if (data.status === 'friends' && data.key) onDone?.(data.key);
    } catch (caught) {
      setNote({ kind: 'error', text: errorText(caught) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="fp-add" onSubmit={submit}>
      <label className="fp-add__row">
        <span className="fp-sr">{t('friends.add')}</span>
        <input
          ref={inputRef}
          value={value}
          maxLength={21}
          placeholder={t('friends.addPlaceholder')}
          autoComplete="off"
          spellCheck={false}
          onChange={event => {
            setValue(event.target.value);
            setNote({ kind: '', text: '' });
          }}
        />
        <button type="submit" disabled={busy || !value.trim()}>
          {busy ? <Loader2 size={14} className="fp-spin" /> : t('friends.addSend')}
        </button>
      </label>
      <p className={`fp-add__note${note.kind ? ` is-${note.kind}` : ''}`} role="status">
        {note.text || t('friends.addHint')}
      </p>
    </form>
  );
}

function FriendsSide({ state, chat, onPick }) {
  const t = useT();
  const relative = useRelativeTime();
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(0);

  const respond = async (id, accept) => {
    setBusy(id);
    try {
      const data = await respondRequest(id, accept);
      if (accept && data.key) onPick(data.key);
    } catch {
      refreshSocial().catch(() => {});
    } finally {
      setBusy(0);
    }
  };

  return (
    <>
      <button
        type="button"
        className={`fp-side__add${adding ? ' is-open' : ''}`}
        aria-expanded={adding}
        onClick={() => setAdding(open => !open)}
      >
        <UserPlus size={15} />
        {t('friends.add')}
      </button>
      {adding ? <AddFriend onDone={key => onPick(key)} /> : null}

      <div className="fp-side__scroll">
        <button
          type="button"
          className={`fp-row fp-row--global${chat === GLOBAL_CHAT ? ' is-active' : ''}`}
          onClick={() => onPick(GLOBAL_CHAT)}
        >
          <span className="fp-avatar fp-avatar--global" aria-hidden="true">
            <Globe2 size={17} />
          </span>
          <span className="fp-row__copy">
            <strong>{t('friends.global')}</strong>
            <span>{t('friends.globalHint')}</span>
          </span>
          {state.global_unread ? <em className="fp-count">{state.global_unread > 99 ? '99+' : state.global_unread}</em> : null}
        </button>

        {state.incoming.length ? (
          <section className="fp-section">
            <h4>{t('friends.requests')}</h4>
            {state.incoming.map(item => (
              <div key={item.id} className="fp-row fp-row--request">
                <Avatar person={item} />
                <span className="fp-row__copy">
                  <PersonName person={item} />
                  <span>@{item.username || '—'}</span>
                </span>
                <span className="fp-row__actions">
                  <button
                    type="button"
                    className="fp-mini fp-mini--ok"
                    disabled={busy === item.id}
                    onClick={() => respond(item.id, true)}
                    aria-label={t('notifications.accept')}
                    title={t('notifications.accept')}
                  >
                    <Check size={14} />
                  </button>
                  <button
                    type="button"
                    className="fp-mini"
                    disabled={busy === item.id}
                    onClick={() => respond(item.id, false)}
                    aria-label={t('notifications.reject')}
                    title={t('notifications.reject')}
                  >
                    <X size={14} />
                  </button>
                </span>
              </div>
            ))}
          </section>
        ) : null}

        <section className="fp-section">
          <h4>{t('friends.list')}</h4>
          {state.friends.length ? (
            state.friends.map(friend => (
              <button
                key={friend.key}
                type="button"
                className={`fp-row${chat === friend.key ? ' is-active' : ''}`}
                onClick={() => onPick(friend.key)}
              >
                <Avatar person={friend} online={friend.online} />
                <span className="fp-row__copy">
                  <PersonName person={friend} />
                  <span>
                    {friend.last
                      ? `${friend.last.mine ? `${t('friends.you')}: ` : ''}${friend.last.text || (friend.last.gif ? t('friends.gif') : '')}`
                      : `@${friend.username}`}
                  </span>
                </span>
                {friend.unread ? (
                  <em className="fp-count">{friend.unread > 99 ? '99+' : friend.unread}</em>
                ) : friend.last ? (
                  <time className="fp-row__time">{relative(friend.last.at)}</time>
                ) : null}
              </button>
            ))
          ) : (
            <p className="fp-empty">{t('friends.empty')}</p>
          )}
        </section>

        {state.outgoing.length ? (
          <section className="fp-section">
            <h4>{t('friends.pending')}</h4>
            {state.outgoing.map(item => (
              <div key={item.id} className="fp-row fp-row--request">
                <Avatar person={item} />
                <span className="fp-row__copy">
                  <PersonName person={item} />
                  <span>
                    <Clock size={11} /> @{item.username || '—'}
                  </span>
                </span>
                <button
                  type="button"
                  className="fp-mini"
                  onClick={() => cancelRequest(item.id).catch(() => {})}
                  aria-label={t('friends.cancel')}
                  title={t('friends.cancel')}
                >
                  <X size={14} />
                </button>
              </div>
            ))}
          </section>
        ) : null}
      </div>
    </>
  );
}

const TABS = ['friends', 'feedback'];

/* Dos listas que no se mezclan: las personas y las conversaciones de Feedback. */
function Sidebar({ state, tab, chat, tick, onTab, onPick }) {
  const t = useT();
  const counts = {
    friends: state.friends.reduce((sum, item) => sum + (item.unread || 0), 0) + state.incoming.length,
    feedback: feedbackUnread(state)
  };
  const move = event => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const next = TABS.find(name => name !== tab);
    onTab(next);
    document.getElementById(`fp-tab-${next}`)?.focus();
  };
  return (
    <aside className="fp-side">
      <div className="fp-tabs" role="tablist" aria-label={t('friends.title')}>
        {TABS.map(name => (
          <button key={name} type="button" role="tab" id={`fp-tab-${name}`} aria-controls="fp-side-list"
            aria-selected={tab === name} tabIndex={tab === name ? 0 : -1} onClick={() => onTab(name)} onKeyDown={move}>
            {t(`${name}.title`)}
            {counts[name] ? <em className="fp-count">{counts[name] > 99 ? '99+' : counts[name]}</em> : null}
          </button>
        ))}
      </div>
      <div className="fp-side__list" id="fp-side-list" role="tabpanel" aria-labelledby={`fp-tab-${tab}`}>
        {tab === 'feedback'
          ? <FeedbackSide state={state} chat={chat} tick={tick} onPick={onPick} />
          : <FriendsSide state={state} chat={chat} onPick={onPick} />}
      </div>
    </aside>
  );
}

/* ── Conversación ──────────────────────────────────────────────────── */

function ReactionBar({ quick, onPick, onClose }) {
  const t = useT();
  const [more, setMore] = useState(false);
  const rootRef = useRef(null);

  useEffect(() => {
    if (more) return undefined;
    const onDown = event => {
      if (!rootRef.current?.contains(event.target)) onClose();
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [more, onClose]);

  return (
    <div className="fp-reactbar" ref={rootRef}>
      {quick.map(emoji => (
        <button key={emoji} type="button" onClick={() => onPick(emoji)} aria-label={emoji}>
          {emoji}
        </button>
      ))}
      <button type="button" className="fp-reactbar__more" onClick={() => setMore(true)} aria-label={t('friends.emoji')}>
        <SmilePlus size={15} />
      </button>
      {more ? (
        <EmojiPicker
          label={t('friends.emoji')}
          onPick={emoji => onPick(emoji)}
          onClose={() => {
            setMore(false);
            onClose();
          }}
        />
      ) : null}
    </div>
  );
}

function Message({ item, isGlobal, quick, grouped, onReply, onChanged, onJump, onMedia }) {
  const t = useT();
  const relative = useRelativeTime();
  const [reacting, setReacting] = useState(false);
  const [flash, setFlash] = useState('');

  const react = async emoji => {
    setReacting(false);
    try {
      await reactMessage(item.id, emoji);
      onChanged();
    } catch {
      /* el siguiente refresco deja el estado real */
    }
  };

  const act = async (fn, done = '') => {
    try {
      await fn(item.id);
      if (done) setFlash(done);
      onChanged();
    } catch {
      setFlash(t('friends.errors.generic'));
    }
  };

  const openAuthor = () => item.author?.username && openProfile({ username: item.author.username });

  return (
    <li
      id={`fp-msg-${item.id}`}
      className={`fp-msg${item.mine ? ' is-mine' : ''}${grouped ? ' is-grouped' : ''}`}
    >
      {!item.mine && !grouped ? (
        <button type="button" className="fp-msg__avatar" onClick={openAuthor} aria-label={t('friends.viewProfile')}>
          {item.author?.staff ? <KinoraAvatar size={30} /> : <Avatar person={item.author} size={30} />}
        </button>
      ) : (
        <span className="fp-msg__avatar" aria-hidden="true" />
      )}
      <div className="fp-msg__body">
        {!grouped && (isGlobal || !item.mine) ? (
          <div className="fp-msg__meta">
            {!item.mine ? (
              <button type="button" className="fp-msg__author" onClick={openAuthor}>
                <PersonName person={item.author} />
              </button>
            ) : null}
            <time>{relative(item.at)}</time>
          </div>
        ) : null}
        <div className="fp-msg__bubble">
          {item.reply ? (
            <button type="button" className="fp-msg__quote" onClick={() => onJump(item.reply.id)}>
              <Reply size={11} />
              <strong>{item.reply.name}</strong>
              <span>
                {item.reply.hidden
                  ? t('friends.deleted')
                  : item.reply.text || (item.reply.gif ? t('friends.gif') : '')}
              </span>
            </button>
          ) : null}
          {item.text ? <p className="fp-msg__text">{item.text}</p> : null}
          {item.gif ? (
            <img
              className="fp-msg__gif"
              src={chatGifUrl(item.gif)}
              alt="GIF"
              loading="lazy"
              decoding="async"
              onLoad={onMedia}
            />
          ) : null}
        </div>
        {item.reactions.length ? (
          <div className="fp-msg__reactions">
            {item.reactions.map(r => (
              <button
                key={r.e}
                type="button"
                className={r.me ? 'is-me' : undefined}
                onClick={() => react(r.e)}
                aria-pressed={r.me}
              >
                <span>{r.e}</span>
                <b>{r.n}</b>
              </button>
            ))}
          </div>
        ) : null}
        {flash ? <p className="fp-msg__flash">{flash}</p> : null}
      </div>
      <div className={`fp-msg__tools${reacting ? ' is-open' : ''}`}>
        <button type="button" onClick={() => setReacting(open => !open)} aria-label={t('friends.react')} title={t('friends.react')}>
          <Smile size={14} />
        </button>
        <button type="button" onClick={() => onReply(item)} aria-label={t('friends.reply')} title={t('friends.reply')}>
          <Reply size={14} />
        </button>
        {isGlobal && !item.mine ? (
          <button
            type="button"
            onClick={() => act(reportMessage, t('friends.reported'))}
            aria-label={t('friends.report')}
            title={t('friends.report')}
          >
            <Flag size={13} />
          </button>
        ) : null}
        {item.can_mute ? (
          <button
            type="button"
            onClick={() => act(id => muteAuthor(id, 60), t('friends.mute'))}
            aria-label={t('friends.mute')}
            title={t('friends.mute')}
          >
            <ShieldOff size={13} />
          </button>
        ) : null}
        {item.can_delete ? (
          <button
            type="button"
            className="is-danger"
            onClick={() => act(deleteMessage)}
            aria-label={t('friends.delete')}
            title={t('friends.delete')}
          >
            <Trash2 size={13} />
          </button>
        ) : null}
        {reacting ? <ReactionBar quick={quick} onPick={react} onClose={() => setReacting(false)} /> : null}
      </div>
    </li>
  );
}

function Composer({ chat, replyTo, onCancelReply, onSent, mutedUntil, quickReplies = false }) {
  const t = useT();
  const { locale } = useI18n();
  const errorText = useErrorText();
  const gifsEnabled = useGifsEnabled();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [picker, setPicker] = useState('');
  const inputRef = useRef(null);

  useEffect(() => {
    setText('');
    setError('');
    setPicker('');
  }, [chat]);

  useEffect(() => {
    if (replyTo) inputRef.current?.focus();
  }, [replyTo]);

  const muted = mutedUntil && mutedUntil * 1000 > Date.now();

  const send = async (payload = {}) => {
    const body = payload.gif ? '' : text.trim();
    if (busy || (!body && !payload.gif)) return;
    setBusy(true);
    setError('');
    try {
      await sendMessage(chat, { text: body, gif: payload.gif || '', replyTo: replyTo?.id || 0 });
      if (!payload.gif) setText('');
      onCancelReply();
      onSent();
    } catch (caught) {
      setError(errorText(caught));
      if (caught?.data?.until) refreshSocial().catch(() => {});
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  const insertEmoji = emoji => {
    const input = inputRef.current;
    if (!input) {
      setText(value => (value + emoji).slice(0, MAX_TEXT));
      return;
    }
    const start = input.selectionStart ?? text.length;
    const end = input.selectionEnd ?? text.length;
    const next = (text.slice(0, start) + emoji + text.slice(end)).slice(0, MAX_TEXT);
    setText(next);
    window.requestAnimationFrame(() => {
      input.focus();
      input.setSelectionRange(start + emoji.length, start + emoji.length);
    });
  };

  const insertReply = reply => {
    setPicker('');
    setText(value => (value.trim() ? `${value.trimEnd()} ${reply}` : reply).slice(0, MAX_TEXT));
    inputRef.current?.focus();
  };

  if (muted) {
    const time = new Date(mutedUntil * 1000).toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' });
    return (
      <div className="fp-composer fp-composer--muted">
        <ShieldOff size={15} />
        {t('friends.muted', { time })}
      </div>
    );
  }

  return (
    <div className="fp-composer">
      {replyTo ? (
        <div className="fp-composer__reply">
          <Reply size={12} />
          <span>
            {t('friends.replyingTo', { name: replyTo.author?.name || '' })}
            <em>{replyTo.text || (replyTo.gif ? t('friends.gif') : '')}</em>
          </span>
          <button type="button" onClick={onCancelReply} aria-label={t('friends.cancel')}>
            <X size={13} />
          </button>
        </div>
      ) : null}
      {error ? <p className="fp-composer__error" role="alert">{error}</p> : null}
      <div className="fp-composer__row">
        <div className="fp-composer__tools">
          <button
            type="button"
            onClick={() => setPicker(open => (open === 'emoji' ? '' : 'emoji'))}
            aria-label={t('friends.emoji')}
            title={t('friends.emoji')}
          >
            <Smile size={17} />
          </button>
          {gifsEnabled ? (
            <button
              type="button"
              className="fp-composer__gif"
              onClick={() => setPicker(open => (open === 'gif' ? '' : 'gif'))}
              aria-label="GIF"
              title="GIF"
            >
              GIF
            </button>
          ) : null}
          {quickReplies ? (
            <QuickReplies open={picker === 'quick'} onPick={insertReply}
              onToggle={() => setPicker(open => (open === 'quick' ? '' : 'quick'))} />
          ) : null}
          {picker === 'emoji' ? (
            <EmojiPicker label={t('friends.emoji')} onPick={insertEmoji} onClose={() => setPicker('')} />
          ) : null}
          {picker === 'gif' ? (
            <GifPicker
              lang={locale}
              previewUrl={id => chatGifUrl(id, true)}
              onClose={() => setPicker('')}
              onPick={id => {
                setPicker('');
                send({ gif: id });
              }}
            />
          ) : null}
        </div>
        <textarea
          ref={inputRef}
          rows={1}
          value={text}
          maxLength={MAX_TEXT}
          placeholder={t('friends.placeholder')}
          onFocus={() => setPicker(open => (open === 'quick' ? '' : open))}
          onChange={event => {
            setText(event.target.value);
            setError('');
          }}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              send();
            }
          }}
          // Solo texto: pegar o soltar imágenes/archivos no hace nada.
          onPaste={event => {
            if (event.clipboardData?.files?.length) event.preventDefault();
          }}
          onDrop={event => event.preventDefault()}
        />
        <button
          type="button"
          className="fp-composer__send"
          onClick={() => send()}
          disabled={busy || !text.trim()}
          aria-label={t('friends.send')}
          title={t('friends.send')}
        >
          {busy ? <Loader2 size={16} className="fp-spin" /> : <SendHorizontal size={16} />}
        </button>
      </div>
    </div>
  );
}

function ChatView({ chat, friend, state, tick, visible, onBack }) {
  const t = useT();
  const isGlobal = chat === GLOBAL_CHAT;
  const isTicket = isTicketChat(chat);
  const [ticket, setTicket] = useState(null);
  const [statusBusy, setStatusBusy] = useState(false);
  const [items, setItems] = useState([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [replyTo, setReplyTo] = useState(null);
  const [mutedUntil, setMutedUntil] = useState(0);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const listRef = useRef(null);
  const stickRef = useRef(true);
  const prependRef = useRef(null);
  const readRef = useRef(-1);
  const backRef = useRef(onBack);
  backRef.current = onBack;

  const load = useCallback(async () => {
    try {
      const data = await fetchMessages(chat);
      setItems(prev => {
        const first = data.items[0]?.id;
        const older = first ? prev.filter(item => item.id < first) : [];
        return [...older, ...data.items];
      });
      setMore(current => (data.items.length ? data.more || current : data.more));
      setMutedUntil(data.muted_until || 0);
      setTicket(data.ticket || null);
    } catch (caught) {
      // Sin amistad o sin red la lista queda como estaba; un feedback ajeno no se puede abrir.
      if (isTicketChat(chat) && caught?.code === 'not_friends') backRef.current(true);
    } finally {
      setLoading(false);
    }
  }, [chat]);

  useEffect(() => {
    setItems([]);
    setMore(false);
    setLoading(true);
    setReplyTo(null);
    setConfirmRemove(false);
    stickRef.current = true;
    readRef.current = -1;
  }, [chat]);

  useEffect(() => {
    load();
  }, [load, tick]);

  useEffect(() => {
    setMutedUntil(isGlobal ? state.muted_until || 0 : 0);
  }, [isGlobal, state.muted_until]);

  // Marca como leído lo último que se ve (solo con el panel abierto).
  useEffect(() => {
    // Un feedback sin respuestas también se marca (id 0): apaga su aviso en la campana.
    const last = items[items.length - 1]?.id ?? (ticket ? 0 : -1);
    if (!visible || last <= readRef.current) return;
    readRef.current = last;
    markRead(chat, last)
      .then(() => refreshSocial())
      .catch(() => {});
  }, [items, ticket, visible, chat]);

  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list) return;
    if (prependRef.current != null) {
      list.scrollTop = list.scrollHeight - prependRef.current;
      prependRef.current = null;
    } else if (stickRef.current) {
      list.scrollTop = list.scrollHeight;
    }
  }, [items]);

  const loadOlder = async () => {
    const first = items[0];
    if (!first) return;
    try {
      const data = await fetchMessages(chat, first.id);
      prependRef.current = listRef.current ? listRef.current.scrollHeight - listRef.current.scrollTop : null;
      setItems(prev => [...data.items.filter(item => item.id < first.id), ...prev]);
      setMore(data.more);
    } catch {
      /* ignore */
    }
  };

  const jump = id => {
    const node = document.getElementById(`fp-msg-${id}`);
    if (!node) return;
    node.scrollIntoView({ block: 'center', behavior: 'smooth' });
    node.classList.add('is-flash');
    window.setTimeout(() => node.classList.remove('is-flash'), 1200);
  };

  const remove = async () => {
    if (!confirmRemove) {
      setConfirmRemove(true);
      return;
    }
    try {
      await removeFriend(chat);
      onBack(true);
    } catch {
      setConfirmRemove(false);
    }
  };

  const changeStatus = async status => {
    setStatusBusy(true);
    try {
      await setFeedbackStatus(ticket.id, status);
    } catch {
      /* se vuelve a leer el estado real */
    }
    await load();
    refreshSocial().catch(() => {});
    setStatusBusy(false);
  };

  return (
    <section className="fp-chat">
      <header className="fp-chat__head">
        <button type="button" className="fp-chat__back" onClick={() => onBack(false)} aria-label={t('friends.back')}>
          <ArrowLeft size={16} />
        </button>
        {isGlobal ? (
          <>
            <span className="fp-avatar fp-avatar--global" aria-hidden="true">
              <Globe2 size={17} />
            </span>
            <span className="fp-chat__title">
              <strong>{t('friends.global')}</strong>
              <span>{t('friends.globalHint')}</span>
            </span>
          </>
        ) : isTicket ? (
          <>
            {ticket?.author ? <Avatar person={ticket.author} /> : <KinoraAvatar />}
            <span className="fp-chat__title">
              {ticket?.author ? <PersonName person={ticket.author} /> : <strong>Kinora</strong>}
              {ticket ? <span>{t(`feedback.categories.${ticket.category}`)}</span> : null}
            </span>
            {ticket && !ticket.manage ? <StatusChip status={ticket.status} /> : null}
          </>
        ) : friend ? (
          <>
            <Avatar person={friend} online={friend.online} />
            <button
              type="button"
              className="fp-chat__title"
              onClick={() => friend.username && openProfile({ username: friend.username })}
              title={t('friends.viewProfile')}
            >
              <PersonName person={friend} />
              <span>{friend.online ? t('friends.online') : `@${friend.username}`}</span>
            </button>
            <button
              type="button"
              className={`fp-chat__remove${confirmRemove ? ' is-confirm' : ''}`}
              onClick={remove}
              onBlur={() => setConfirmRemove(false)}
              title={confirmRemove ? t('friends.removeConfirm', { name: friend.name }) : t('friends.removeFriend')}
              aria-label={t('friends.removeFriend')}
            >
              <UserMinus size={15} />
              {confirmRemove ? <span>{t('friends.removeFriend')}?</span> : null}
            </button>
          </>
        ) : null}
      </header>
      {ticket?.manage ? (
        <TicketStatus status={ticket.status} followUp={ticket.follow_up} busy={statusBusy} onChange={changeStatus} />
      ) : null}

      <ol
        className="fp-chat__list"
        ref={listRef}
        onScroll={event => {
          const el = event.currentTarget;
          stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        {more ? (
          <li className="fp-chat__older">
            <button type="button" onClick={loadOlder}>
              {t('friends.older')}
            </button>
          </li>
        ) : null}
        {ticket && !more ? <TicketCard ticket={ticket} /> : null}
        {loading ? (
          <li className="fp-chat__state">
            <Loader2 size={18} className="fp-spin" />
          </li>
        ) : items.length ? (
          items.map((item, index) => {
            const prev = items[index - 1];
            const grouped = Boolean(
              prev && !prev.mine === !item.mine && prev.author?.name === item.author?.name &&
                item.at - prev.at < 180 && !item.reply
            );
            return (
              <Message
                key={item.id}
                item={item}
                isGlobal={isGlobal}
                quick={state.quick}
                grouped={grouped}
                onReply={setReplyTo}
                onJump={jump}
                onChanged={load}
                onMedia={() => {
                  // Un GIF que termina de cargar empuja el chat: se vuelve al final.
                  const list = listRef.current;
                  if (list && stickRef.current) list.scrollTop = list.scrollHeight;
                }}
              />
            );
          })
        ) : (
          <li className="fp-chat__state">
            {!isTicket ? t('friends.noMessages') : ticket && !ticket.author ? t('feedback.chatEmpty') : null}
          </li>
        )}
      </ol>

      <Composer
        chat={chat}
        replyTo={replyTo}
        onCancelReply={() => setReplyTo(null)}
        mutedUntil={mutedUntil}
        quickReplies={Boolean(ticket?.author)}
        onSent={() => {
          stickRef.current = true;
          load();
          if (ticket?.manage) announceFeedbackChange();
        }}
      />
      <p className="fp-chat__note">
        <Lock size={10} />
        {t(isTicket && !ticket?.author ? 'feedback.chatNote' : 'friends.encrypted')}
      </p>
    </section>
  );
}

/* ── Panel y barra minimizada ─────────────────────────────────────── */

function clampDock(x) {
  const max = Math.max(8, window.innerWidth - DOCK_WIDTH - 8);
  return Math.min(Math.max(8, x), max);
}

function Dock({ unread, chatName, onRestore, onClose }) {
  const t = useT();
  const [x, setX] = useState(() => {
    const stored = Number(localStorage.getItem(DOCK_KEY));
    return clampDock(Number.isFinite(stored) && stored > 0 ? stored : window.innerWidth - DOCK_WIDTH - 24);
  });
  const drag = useRef(null);

  useEffect(() => {
    const onResize = () => setX(current => clampDock(current));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const onPointerDown = event => {
    if (event.button !== 0) return;
    drag.current = { start: event.clientX, origin: x, moved: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPointerMove = event => {
    const state = drag.current;
    if (!state) return;
    const dx = event.clientX - state.start;
    if (!state.moved && Math.abs(dx) < 5) return;
    state.moved = true;
    setX(clampDock(state.origin + dx));
  };
  const onPointerUp = () => {
    const state = drag.current;
    drag.current = null;
    if (!state) return;
    if (state.moved) {
      try {
        localStorage.setItem(DOCK_KEY, String(Math.round(x)));
      } catch {
        /* ignore */
      }
    } else {
      onRestore();
    }
  };

  return (
    <div
      className={`fp-dock${unread ? ' has-unread' : ''}`}
      style={{ left: x, width: DOCK_WIDTH }}
      role="button"
      tabIndex={0}
      aria-label={t('friends.restore')}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => {
        drag.current = null;
      }}
      onKeyDown={event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onRestore();
        }
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          const next = clampDock(x + (event.key === 'ArrowLeft' ? -40 : 40));
          setX(next);
          try {
            localStorage.setItem(DOCK_KEY, String(next));
          } catch {
            /* ignore */
          }
        }
      }}
    >
      <span className="fp-dock__grip" aria-hidden="true" />
      <span className="fp-dock__icon" aria-hidden="true">
        <MessageCircle size={17} />
        {unread ? <i className="fp-dock__dot" /> : null}
      </span>
      <span className="fp-dock__copy">
        <strong>{t('friends.title')}</strong>
        {chatName ? <span>{chatName}</span> : null}
      </span>
      {unread ? <em className="fp-count">{unread > 99 ? '99+' : unread}</em> : null}
      <ChevronUp size={16} />
      <button
        type="button"
        className="fp-dock__close"
        aria-label={t('friends.close')}
        title={t('friends.close')}
        // Sin esto el gesto llegaría a la barra, que arrastra o abre el chat.
        onPointerDown={event => event.stopPropagation()}
        onPointerUp={event => event.stopPropagation()}
        onKeyDown={event => event.stopPropagation()}
        onClick={onClose}
      >
        <X size={15} />
      </button>
    </div>
  );
}

export default function FriendsPanel({ mode, chat, request, onChat, onMode }) {
  const t = useT();
  const { user } = useAuth();
  const state = useSocial(user?.id);
  const [tick, setTick] = useState(0);
  const [mobileChat, setMobileChat] = useState(Boolean(chat));
  const isGlobal = chat === GLOBAL_CHAT;
  const isTicket = isTicketChat(chat);
  const open = mode === 'open';
  const [tab, setTab] = useState(isTicket ? 'feedback' : 'friends');

  useEffect(() => {
    if (chat) setTab(isTicketChat(chat) ? 'feedback' : 'friends');
    if (request) setMobileChat(Boolean(chat));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request, chat]);

  // Tiempo real: long-poll mientras el panel exista (abierto o minimizado).
  useEffect(() => {
    if (!user?.id) return undefined;
    let alive = true;
    const controller = new AbortController();
    (async () => {
      let v = -1;
      while (alive) {
        try {
          const { status, data } = await waitSocial(v, isGlobal, controller.signal);
          if (!alive) break;
          if (status === 401) break;
          if (!data?.ok) {
            await sleep(5000);
            continue;
          }
          const changed = data.changed || v < 0;
          v = data.v;
          if (changed) {
            await refreshSocial().catch(() => {});
            setTick(n => n + 1);
          }
        } catch {
          if (!alive) break;
          await sleep(4000);
        }
      }
    })();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [user?.id, isGlobal]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('.profile, .fp-reactbar')) return;
      onMode('min');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onMode]);

  const friend = useMemo(() => state.friends.find(item => item.key === chat) || null, [state.friends, chat]);
  // Si la amistad se rompe, se vuelve a la lista.
  useEffect(() => {
    if (state.ready && chat && chat !== GLOBAL_CHAT && !isTicket && !friend) onChat('');
  }, [state.ready, chat, isTicket, friend, onChat]);

  const pick = key => {
    onChat(key);
    setMobileChat(true);
  };

  const unread = unreadTotal(state);
  const active = friend || state.tickets.find(item => item.key === chat);
  const activeName = isGlobal ? t('friends.global')
    : friend ? friend.name : active ? 'Kinora' : isTicket ? t('feedback.title') : '';
  const chatName = active?.unread ? t('friends.wroteYou', { name: activeName })
    : activeName || (state.incoming.length ? t('friends.requests') : '');

  if (!open) {
    return createPortal(
      <Dock unread={unread} chatName={chatName} onRestore={() => onMode('open')} onClose={() => onMode('closed')} />,
      document.body
    );
  }

  return createPortal(
    <section className={`fp${mobileChat && chat ? ' is-chat' : ''}`} role="dialog" aria-label={t('friends.title')}>
      <header className="fp__head">
        <MessageCircle size={16} />
        <strong>{t('friends.title')}</strong>
        {unread ? <em className="fp-count">{unread > 99 ? '99+' : unread}</em> : null}
        <span className="fp__spacer" />
        <button type="button" onClick={() => onMode('min')} aria-label={t('friends.minimize')} title={t('friends.minimize')}>
          <Minus size={16} />
        </button>
        <button type="button" onClick={() => onMode('closed')} aria-label={t('friends.close')} title={t('friends.close')}>
          <X size={16} />
        </button>
      </header>
      <div className="fp__body">
        <Sidebar state={state} tab={tab} chat={chat} tick={tick} onTab={setTab} onPick={pick} />
        {chat && isTicket === (tab === 'feedback') && (isGlobal || isTicket || friend) ? (
          <ChatView
            key={chat}
            chat={chat}
            friend={friend}
            state={state}
            tick={tick}
            visible={open && !document.hidden}
            onBack={removed => {
              setMobileChat(false);
              if (removed) onChat('');
            }}
          />
        ) : (
          <div className="fp-chat fp-chat--empty">
            <MessageCircle size={28} />
            <p>{t(tab === 'feedback' ? 'feedback.pickChat' : 'friends.pickChat')}</p>
          </div>
        )}
      </div>
    </section>,
    document.body
  );
}
