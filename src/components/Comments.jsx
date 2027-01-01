import { useEffect, useRef, useState } from 'react';
import { Flag, Heart, LogIn, MessageCircle, Send, Smile, Trash2, X } from 'lucide-react';
import { useT, useI18n } from '../i18n';
import { useAuth } from '../lib/auth';
import { useSettings } from '../lib/settings';
import GifPicker, { GifImage, useGifsEnabled } from './GifPicker';
import MentionSuggest from './MentionSuggest';
import MiniMarkdown from './MiniMarkdown';
import RichText from './RichText';
import { nameClass, nameStyle, openProfile } from '../lib/profile';
import { useRelativeTime } from '../lib/relativeTime';
import { requestAchievementCheck } from '../lib/achievements';
import './Comments.css';

const TAGS = ['theory', 'spoiler', 'question', 'favorite'];

/** Comentario con la etiqueta «Spoiler»: oculto hasta que se pulsa, como en Discord. */
function SpoilerGate({ label, children }) {
  const [shown, setShown] = useState(false);
  if (shown) return <div className="cmt__spoiler is-shown">{children}</div>;
  return (
    <div
      className="cmt__spoiler"
      role="button"
      tabIndex={0}
      onClick={() => setShown(true)}
      onKeyDown={event => (event.key === 'Enter' || event.key === ' ') && setShown(true)}
    >
      <div className="cmt__spoiler-inner" aria-hidden="true">
        {children}
      </div>
      <span className="cmt__spoiler-label">{label}</span>
    </div>
  );
}

const leafText = mentions => text => <RichText text={text} mentions={mentions} />;
const MAX_TAGS = 2;
const MAX_LEN = 1200;

/** Emojis rápidos del compositor (sin dependencias ni teclado del sistema). */
const EMOJIS = ['😀', '😂', '😍', '🥰', '😮', '😢', '😡', '🤔', '👍', '👎', '👏', '🙌', '🔥', '❤️', '💔', '🎬', '🍿', '👀', '💯', '✨'];

const openLogin = () => window.dispatchEvent(new Event('kinora:login'));

const initials = name =>
  String(name || '?')
    .replace(/[^a-zA-Z0-9 ]+/g, ' ')
    .trim()
    .slice(0, 2)
    .toUpperCase() || '?';

const hueOf = name => {
  let total = 0;
  for (let i = 0; i < String(name).length; i += 1) total = (total * 31 + name.charCodeAt(i)) % 360;
  return total;
};

async function apiJson(url, options = {}) {
  const response = await fetch(url, { cache: 'no-store', credentials: 'same-origin', ...options });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (response.status === 401) return { ok: false, error: 'auth_required' };
  return data || { ok: false, error: `http_${response.status}` };
}

function Avatar({ name, avatar, size = 36 }) {
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    setBroken(false);
  }, [avatar]);

  return (
    <span
      className="cmt__avatar"
      style={{ '--cmt-hue': hueOf(name), width: size, height: size, fontSize: Math.round(size * 0.36) }}
      aria-hidden="true"
    >
      {avatar && !broken ? (
        <img src={avatar} alt="" referrerPolicy="no-referrer" loading="lazy" onError={() => setBroken(true)} />
      ) : (
        initials(name)
      )}
    </span>
  );
}

export default function Comments({ titleKey = '' }) {
  const t = useT();
  const relative = useRelativeTime();
  const { user } = useAuth();
  const { settings } = useSettings();
  const composerName = settings.alias || user?.name || '';
  const tRef = useRef(t);
  tRef.current = t;

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [sort, setSort] = useState('new');
  const [nextBefore, setNextBefore] = useState(null);
  const [hasMore, setHasMore] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);

  const [draft, setDraft] = useState('');
  const [gif, setGif] = useState('');
  const [gifOpen, setGifOpen] = useState(false);
  const gifsEnabled = useGifsEnabled();
  const { locale: gifLang } = useI18n();
  const [emojiOpen, setEmojiOpen] = useState(false);
  const inputRef = useRef(null);
  const emojiRef = useRef(null);
  const [tags, setTags] = useState([]);
  const [sending, setSending] = useState(false);
  const [composeError, setComposeError] = useState('');

  const [replyingTo, setReplyingTo] = useState(null);
  const [replyDraft, setReplyDraft] = useState('');
  const replyRef = useRef(null);
  const [replySending, setReplySending] = useState(false);
  const [reported, setReported] = useState({});

  useEffect(() => {
    if (!emojiOpen) return undefined;
    const onDown = event => {
      if (!emojiRef.current?.contains(event.target)) setEmojiOpen(false);
    };
    const onKey = event => {
      if (event.key === 'Escape') setEmojiOpen(false);
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [emojiOpen]);

  useEffect(() => {
    if (!titleKey) return undefined;
    let alive = true;
    setLoading(true);
    setError('');
    const params = new URLSearchParams({ title: titleKey, sort });
    apiJson(`/api/comments?${params.toString()}`)
      .then(data => {
        if (!alive) return;
        if (!data?.ok) {
          setError(tRef.current('comments.errors.load'));
          setItems([]);
          setLoading(false);
          return;
        }
        setItems(data.items || []);
        setTotal(data.total || 0);
        setNextBefore(data.next_before ?? null);
        setHasMore(Boolean(data.has_more));
        setLoading(false);
      })
      .catch(() => {
        if (!alive) return;
        setError(tRef.current('comments.errors.load'));
        setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [titleKey, sort, reloadToken]);

  const messageFor = code => {
    if (code === 'too_long') return t('comments.errors.long', { n: MAX_LEN });
    if (code === 'daily_limit') return t('comments.errors.daily');
    if (code === 'banned') return t('comments.errors.banned');
    if (code === 'empty') return t('comments.errors.empty');
    return t('comments.errors.generic');
  };

  const toggleTag = tag =>
    setTags(current =>
      current.includes(tag) ? current.filter(item => item !== tag) : current.length >= MAX_TAGS ? current : [...current, tag]
    );

  const loadMore = async () => {
    if (!hasMore || loadingMore) return;
    setLoadingMore(true);
    const params = new URLSearchParams({ title: titleKey, sort, before: String(nextBefore || '') });
    const data = await apiJson(`/api/comments?${params.toString()}`);
    setLoadingMore(false);
    if (!data?.ok) return;
    setItems(current => {
      const seen = new Set(current.map(item => item.id));
      return [...current, ...(data.items || []).filter(item => !seen.has(item.id))];
    });
    setNextBefore(data.next_before ?? null);
    setHasMore(Boolean(data.has_more));
  };

  const insertEmoji = emoji => {
    const input = inputRef.current;
    const start = input?.selectionStart ?? draft.length;
    const end = input?.selectionEnd ?? start;
    const next = `${draft.slice(0, start)}${emoji}${draft.slice(end)}`.slice(0, MAX_LEN);
    setDraft(next);
    setEmojiOpen(false);
    // Devuelve el foco al final del emoji para seguir escribiendo.
    window.requestAnimationFrame(() => {
      const position = Math.min(start + emoji.length, next.length);
      input?.focus();
      input?.setSelectionRange(position, position);
    });
  };

  const send = async () => {
    const text = draft.trim();
    if ((!text && !gif) || sending) return;
    if (!user) {
      openLogin();
      return;
    }
    setSending(true);
    setComposeError('');
    setNotice('');
    const data = await apiJson('/api/comments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title_key: titleKey, body: text, tags, gif: gif || undefined }),
    });
    setSending(false);
    if (!data?.ok) {
      if (data?.error === 'auth_required') {
        openLogin();
        return;
      }
      setComposeError(messageFor(data?.error));
      return;
    }
    setItems(current => [{ ...data.comment, replies: [] }, ...current]);
    setTotal(current => current + 1);
    setDraft('');
    setGif('');
    setTags([]);
    if (data.pending) setNotice(t('comments.pendingNote'));
    else requestAchievementCheck();
  };

  const sendReply = async parent => {
    const text = replyDraft.trim();
    if (!text || replySending) return;
    if (!user) {
      openLogin();
      return;
    }
    setReplySending(true);
    const data = await apiJson('/api/comments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title_key: titleKey, body: text, parent_id: parent.id }),
    });
    setReplySending(false);
    if (!data?.ok) {
      if (data?.error === 'auth_required') {
        openLogin();
        return;
      }
      setNotice(messageFor(data?.error));
      return;
    }
    setItems(current =>
      current.map(item =>
        item.id === parent.id ? { ...item, replies: [...item.replies, { ...data.comment, replies: [] }] } : item
      )
    );
    setTotal(current => current + 1);
    setReplyDraft('');
    setReplyingTo(null);
    if (data.pending) setNotice(t('comments.pendingNote'));
  };

  const voteOn = async (comment, parentId = null) => {
    if (!user) {
      openLogin();
      return;
    }
    const value = comment.liked ? 0 : 1;
    const data = await apiJson(`/api/comments/${comment.id}/vote`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value }),
    });
    if (!data?.ok) return;
    const patch = entry => ({ ...entry, likes: data.likes, liked: data.liked, disliked: data.disliked });
    setItems(current =>
      parentId
        ? current.map(entry =>
            entry.id === parentId
              ? { ...entry, replies: entry.replies.map(reply => (reply.id === comment.id ? patch(reply) : reply)) }
              : entry
          )
        : current.map(entry => (entry.id === comment.id ? patch(entry) : entry))
    );
  };

  const reactOn = async (comment, emoji) => {
    if (!user) {
      openLogin();
      return;
    }
    const data = await apiJson(`/api/comments/${comment.id}/react`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emoji }),
    });
    if (!data?.ok) return;
    const patch = entry => (entry.id === comment.id ? { ...entry, reactions: data.reactions } : entry);
    setItems(current => current.map(entry => ({ ...patch(entry), replies: entry.replies.map(patch) })));
  };

  const remove = async comment => {
    if (!user) return;
    const data = await apiJson(`/api/comments/${comment.id}`, { method: 'DELETE' });
    if (!data?.ok) {
      setNotice(data?.error === 'too_late' ? t('comments.errors.tooLate') : messageFor(data?.error));
      return;
    }
    setItems(current =>
      current.map(entry => {
        if (entry.id === comment.id) return { ...entry, status: 'deleted', body: '' };
        return {
          ...entry,
          replies: entry.replies.map(reply =>
            reply.id === comment.id ? { ...reply, status: 'deleted', body: '' } : reply
          ),
        };
      })
    );
  };

  const report = async comment => {
    if (!user) {
      openLogin();
      return;
    }
    const data = await apiJson(`/api/comments/${comment.id}/report`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: 'user_report' }),
    });
    if (data?.ok) {
      setReported(current => ({ ...current, [comment.id]: true }));
      setNotice(t('comments.reportThanks'));
    }
  };

  const likeButton = (comment, parentId = null) => (
    <button
      type="button"
      className="cmt__action"
      data-on={comment.liked ? '' : undefined}
      onClick={() => voteOn(comment, parentId)}
      aria-pressed={Boolean(comment.liked)}
    >
      <Heart size={14} fill={comment.liked ? 'currentColor' : 'none'} />
      {comment.likes > 0 ? comment.likes : t('comments.like')}
    </button>
  );

  const commentRow = (comment, parentId = null) => {
    const deleted = comment.status === 'deleted';
    return (
      <div className="cmt__item" key={comment.id}>
        {comment.author?.username ? (
          <button type="button" className="cmt__who" onClick={() => openProfile({ username: comment.author.username })}>
            <Avatar name={comment.author?.name} avatar={comment.author?.avatar} size={parentId ? 28 : 36} />
          </button>
        ) : (
          <Avatar name={comment.author?.name} avatar={comment.author?.avatar} size={parentId ? 28 : 36} />
        )}
        <div className="cmt__body">
          <div className="cmt__meta">
            {comment.author?.username ? (
              <button
                type="button"
                className={`cmt__who cmt__who--name ${nameClass(comment.author.badge)}`}
                title={`@${comment.author.username}`}
                style={nameStyle(comment.author.font)}
                onClick={() => openProfile({ username: comment.author.username })}
              >
                {comment.author.name || 'Kinora'}
              </button>
            ) : (
              <strong className={nameClass(comment.author?.badge)} style={nameStyle(comment.author?.font)}>{comment.author?.name || 'Kinora'}</strong>
            )}
            {comment.mine ? <span className="cmt__badge">{t('comments.you')}</span> : null}
            {comment.status === 'pending' ? (
              <span className="cmt__badge cmt__badge--pending">{t('comments.pendingBadge')}</span>
            ) : null}
            <span className="cmt__time">{relative(comment.created_at)}</span>
            {comment.edited && !deleted ? <span className="cmt__edited">{t('comments.edited')}</span> : null}
          </div>

          {(() => {
            const content = (
              <>
                {deleted || comment.body ? (
                  <div className={`cmt__text${deleted ? ' cmt__text--muted' : ''}`}>
                    {deleted ? (
                      t('comments.deleted')
                    ) : (
                      <MiniMarkdown text={comment.body} leaf={leafText(comment.mentions)} />
                    )}
                  </div>
                ) : null}
                {!deleted && comment.gif ? <GifImage id={comment.gif} /> : null}
              </>
            );
            return !deleted && comment.tags?.includes('spoiler') ? (
              <SpoilerGate label={t('comments.spoilerReveal')}>{content}</SpoilerGate>
            ) : (
              content
            );
          })()}

          {comment.tags?.length && !deleted ? (
            <div className="cmt__chips">
              {comment.tags.map(tag => (
                <span key={tag} className="cmt__chip">
                  {t(`comments.tag.${tag}`)}
                </span>
              ))}
            </div>
          ) : null}

          {comment.reactions?.length && !deleted ? (
            <div className="cmt__chips">
              {comment.reactions.map(({ e, n, me }) => (
                <button key={e} type="button" className="cmt__reaction" aria-pressed={me} aria-label={`${e} ${n}`} onClick={() => reactOn(comment, e)}>
                  {e}{n > 1 ? <b>{n}</b> : null}
                </button>
              ))}
            </div>
          ) : null}

          {!deleted ? (
            <div className="cmt__actions">
              {likeButton(comment, parentId)}
              {!parentId ? (
                <button
                  type="button"
                  className="cmt__action"
                  onClick={() => {
                    setReplyingTo(current => (current === comment.id ? null : comment.id));
                    setReplyDraft('');
                  }}
                >
                  <MessageCircle size={14} />
                  {t('comments.reply')}
                </button>
              ) : null}
              {comment.mine ? (
                <button
                  type="button"
                  className="cmt__action cmt__action--danger"
                  onClick={() => remove(comment)}
                  aria-label={t('comments.delete')}
                  title={t('comments.delete')}
                >
                  <Trash2 size={13} />
                </button>
              ) : reported[comment.id] ? null : (
                <button
                  type="button"
                  className="cmt__action"
                  onClick={() => report(comment)}
                  aria-label={t('comments.report')}
                  title={t('comments.report')}
                >
                  <Flag size={13} />
                </button>
              )}
            </div>
          ) : null}

          {!parentId && replyingTo === comment.id ? (
            <div className="cmt__replybox">
              <MentionSuggest inputRef={replyRef} value={replyDraft} onChange={setReplyDraft} />
              <input
                ref={replyRef}
                type="text"
                value={replyDraft}
                onChange={event => setReplyDraft(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter' && !event.shiftKey) sendReply(comment);
                }}
                placeholder={t('comments.replyPlaceholder', { name: comment.author?.name || '' })}
                aria-label={t('comments.reply')}
                maxLength={MAX_LEN}
              />
              <button
                type="button"
                className="cmt__replysend"
                onClick={() => sendReply(comment)}
                disabled={!replyDraft.trim() || replySending}
              >
                {t('comments.send')}
              </button>
              <button
                type="button"
                className="cmt__cancel"
                onClick={() => setReplyingTo(null)}
                aria-label={t('comments.cancel')}
                title={t('comments.cancel')}
              >
                <X size={14} />
              </button>
            </div>
          ) : null}

          {!parentId && comment.replies?.length ? (
            <ul className="cmt__replies">
              {comment.replies.map(reply => (
                <li key={reply.id} className="cmt__reply">
                  {commentRow(reply, comment.id)}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      </div>
    );
  };

  return (
    <section className="cmt" aria-label={t('comments.title')}>
      <header className="cmt__head">
        <h2>{t('comments.title')}</h2>
        <span className="cmt__count">{t('comments.count', { n: total })}</span>
        {items.length > 1 ? (
          <div className="cmt__sort" role="group" aria-label={t('comments.sort')}>
            <button type="button" data-on={sort === 'new' ? '' : undefined} onClick={() => setSort('new')}>
              {t('comments.sortNew')}
            </button>
            <button type="button" data-on={sort === 'top' ? '' : undefined} onClick={() => setSort('top')}>
              {t('comments.sortTop')}
            </button>
          </div>
        ) : null}
      </header>

      {user ? (
        <div className="cmt__composer">
          <Avatar name={composerName} avatar={user.avatar} />
          <div className="cmt__composer-body">
            <MentionSuggest inputRef={inputRef} value={draft} onChange={setDraft} />
            <textarea
              ref={inputRef}
              className="cmt__input"
              rows={2}
              value={draft}
              maxLength={MAX_LEN}
              onChange={event => setDraft(event.target.value)}
              placeholder={t('comments.placeholder')}
              aria-label={t('comments.placeholder')}
              onKeyDown={event => {
                if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) send();
              }}
            />
            <div className="cmt__tags" role="group" aria-label={t('comments.tags')}>
              <span className="cmt__tags-label">{t('comments.tags')}</span>
              {TAGS.map(tag => (
                <button
                  key={tag}
                  type="button"
                  className="cmt__tag"
                  data-on={tags.includes(tag) ? '' : undefined}
                  aria-pressed={tags.includes(tag)}
                  onClick={() => toggleTag(tag)}
                >
                  {t(`comments.tag.${tag}`)}
                </button>
              ))}
              <span className="cmt__tags-hint">{t('comments.tagHint', { n: MAX_TAGS })}</span>
            </div>
            {gif ? (
              <div className="cmt__gif-preview">
                <GifImage id={gif} />
                <button type="button" onClick={() => setGif('')} aria-label={t('comments.gifRemove')}>
                  <X size={13} />
                </button>
              </div>
            ) : null}
            {composeError ? (
              <p className="cmt__error" role="alert">
                {composeError}
              </p>
            ) : null}
            <div className="cmt__composer-actions">
              <div className="cmt__composer-tools">
                <div className="cmt__emoji" ref={emojiRef}>
                  <button
                    type="button"
                    className="cmt__emoji-btn"
                    aria-label={t('comments.emojis')}
                    aria-expanded={emojiOpen}
                    data-on={emojiOpen ? '' : undefined}
                    onClick={() => setEmojiOpen(value => !value)}
                  >
                    <Smile size={16} />
                  </button>
                  {emojiOpen ? (
                    <div className="cmt__emoji-panel" role="group" aria-label={t('comments.emojis')}>
                      {EMOJIS.map(emoji => (
                        <button
                          key={emoji}
                          type="button"
                          className="cmt__emoji-opt"
                          aria-label={emoji}
                          onClick={() => insertEmoji(emoji)}
                        >
                          {emoji}
                        </button>
                      ))}
                    </div>
                  ) : null}
                </div>
                {gifsEnabled ? (
                  <div className="cmt__gif">
                    <button
                      type="button"
                      className="cmt__emoji-btn cmt__gif-btn"
                      aria-label="GIF"
                      aria-expanded={gifOpen}
                      data-on={gifOpen ? '' : undefined}
                      onClick={() => setGifOpen(value => !value)}
                    >
                      GIF
                    </button>
                    {gifOpen ? (
                      <GifPicker
                        lang={gifLang}
                        labels={{
                          search: t('comments.gifSearch'),
                          empty: t('comments.gifEmpty'),
                          error: t('comments.gifError'),
                          close: t('comments.cancel')
                        }}
                        onClose={() => setGifOpen(false)}
                        onPick={id => {
                          setGif(id);
                          setGifOpen(false);
                        }}
                      />
                    ) : null}
                  </div>
                ) : null}
                <span className="cmt__local">{t('comments.publicNote')}</span>
              </div>
              <button type="button" className="cmt__send" onClick={send} disabled={(!draft.trim() && !gif) || sending}>
                <Send size={14} />
                {sending ? t('comments.sending') : t('comments.send')}
              </button>
            </div>
          </div>
        </div>
      ) : (
        <div className="cmt__gate">
          <div>
            <strong>{t('comments.loginCta')}</strong>
            <p>{t('comments.loginHint')}</p>
          </div>
          <button type="button" className="cmt__send" onClick={openLogin}>
            <LogIn size={14} />
            {t('auth.login')}
          </button>
        </div>
      )}

      {notice ? (
        <p className="cmt__notice" role="status">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p className="cmt__error" role="alert">
          {error}
        </p>
      ) : null}

      {loading ? (
        <p className="cmt__state">{t('comments.loading')}</p>
      ) : items.length ? (
        <ul className="cmt__list">{items.map(comment => <li key={comment.id}>{commentRow(comment)}</li>)}</ul>
      ) : !error ? (
        <p className="cmt__state">{t('comments.empty')}</p>
      ) : null}

      {hasMore ? (
        <button type="button" className="cmt__more" onClick={loadMore} disabled={loadingMore}>
          {loadingMore ? t('common.loading') : t('comments.more')}
        </button>
      ) : null}
    </section>
  );
}
