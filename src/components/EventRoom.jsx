import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  Ban,
  Check,
  Flame,
  Grid2x2,
  LayoutTemplate,
  Link2,
  Loader2,
  Lock,
  LogIn,
  MicOff,
  Radio,
  RefreshCw,
  Search,
  Shield,
  Volume2,
  VolumeX,
  X
} from 'lucide-react';
import ChatPanel from './ChatPanel';
import Psalm91 from './Psalm91';
import { endEvent, fetchEvent, inviteUrl, moderateEvent, updateEvent, SOURCE_LABEL } from '../lib/events';
import { useAuth } from '../lib/auth';
import { useT } from '../i18n';
import './Events.css';

const LAYOUTS = [1, 2, 3, 4];
const MINUTES = [5, 10, 30, 60, 1440];
const SLOW_MODES = [0, 5, 10, 30, 60];

/*
 * Las cuatro pantallas no pueden arrancar con sonido: el navegador bloquea el
 * autoplay audible y solo deja sonar un reproductor. Todas nacen silenciadas y
 * cada una tiene su botón de audio; al activar una se silencian las demás.
 *
 * Plataforma por plataforma:
 *  · YouTube — IFrame API (enablejsapi + postMessage mute/unMute), sin recargar.
 *  · Twitch  — SDK oficial (Twitch.Player + setMuted), sin recargar.
 *  · Kick    — su embed solo acepta `muted` en la URL: no publica API ni
 *              protocolo postMessage para cambiar el audio después de cargar.
 */
function playerSrc(slot, host, muted) {
  if (!slot) return '';
  if (slot.kind === 'youtube') {
    const origin = typeof window === 'undefined' ? '' : window.location.origin;
    return `https://www.youtube.com/embed/${encodeURIComponent(
      slot.ref
    )}?autoplay=1&rel=0&modestbranding=1&enablejsapi=1&mute=${muted ? 1 : 0}&origin=${encodeURIComponent(
      origin
    )}`;
  }
  if (slot.kind === 'kick') {
    // Lo único que documenta Kick: el estado inicial viaja en la URL.
    return `https://player.kick.com/${encodeURIComponent(slot.ref)}?autoplay=true&muted=${
      muted ? 'true' : 'false'
    }`;
  }
  return '';
}

/* ── Twitch: SDK oficial ─────────────────────────────────────────────── */

let twitchApi = null;

function loadTwitchApi() {
  if (typeof window === 'undefined') return Promise.resolve(null);
  if (window.Twitch?.Player) return Promise.resolve(window.Twitch);
  if (twitchApi) return twitchApi;
  twitchApi = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://player.twitch.tv/js/embed/v1.js';
    script.async = true;
    script.dataset.kinoraTwitch = 'true';
    script.addEventListener('load', () => {
      if (window.Twitch?.Player) resolve(window.Twitch);
      else reject(new Error('twitch_api'));
    });
    script.addEventListener('error', () => {
      twitchApi = null;
      script.remove();
      reject(new Error('twitch_api'));
    });
    document.head.appendChild(script);
  });
  return twitchApi;
}

// Nivel de cada reproductor antes de silenciarlo, para devolverlo igual.
const twitchVolumes = new WeakMap();

function applyTwitchAudio(player, muted) {
  if (!player) return;
  try {
    if (muted) {
      const current = player.getVolume();
      if (typeof current === 'number' && current > 0) twitchVolumes.set(player, current);
      player.setMuted(true);
      // En algunas versiones del SDK setMuted(true) se queda corto; el volumen 0
      // sí calla. El nivel real queda guardado para restaurarlo sin tocarlo.
      player.setVolume(0);
      return;
    }
    player.setMuted(false);
    player.setVolume(twitchVolumes.get(player) ?? 1);
  } catch {
    /* el reproductor todavía no está listo: el evento ready lo reintenta */
  }
}

/** Twitch crea su propio iframe dentro de un div; ahí sí se manda el audio. */
function TwitchMedia({ channel, host, muted }) {
  const boxRef = useRef(null);
  const playerRef = useRef(null);
  const mutedRef = useRef(muted);
  const [failed, setFailed] = useState(false);
  mutedRef.current = muted;

  useEffect(() => {
    let disposed = false;
    playerRef.current = null;
    setFailed(false);
    loadTwitchApi()
      .then(Twitch => {
        if (disposed || !boxRef.current) return;
        const player = new Twitch.Player(boxRef.current, {
          channel,
          width: '100%',
          height: '100%',
          parent: host ? [host] : undefined,
          autoplay: true,
          muted: true
        });
        playerRef.current = player;
        const sync = () => applyTwitchAudio(player, mutedRef.current);
        try {
          player.addEventListener('ready', sync);
        } catch {
          /* addEventListener opcional */
        }
        sync();
      })
      .catch(() => {
        if (!disposed) setFailed(true);
      });

    return () => {
      disposed = true;
      try {
        playerRef.current?.destroy?.();
      } catch {
        /* ya estaba destruido */
      }
      playerRef.current = null;
      boxRef.current?.replaceChildren();
    };
  }, [channel, host]);

  useEffect(() => {
    applyTwitchAudio(playerRef.current, muted);
  }, [muted]);

  if (failed) {
    // Sin SDK (bloqueador de scripts, red) se cae al iframe, que al menos
    // arranca silenciado; el audio queda como en Kick.
    return (
      <iframe
        className="evscreen__frame"
        src={`https://player.twitch.tv/?channel=${encodeURIComponent(channel)}&parent=${encodeURIComponent(
          host
        )}&autoplay=true&muted=${muted ? 'true' : 'false'}`}
        title="Twitch"
        allow="autoplay; fullscreen; encrypted-media; picture-in-picture"
        allowFullScreen
      />
    );
  }
  return <div className="evscreen__frame evscreen__frame--twitch" ref={boxRef} />;
}

function Screen({
  slot,
  host,
  index,
  editable,
  draft,
  onDraft,
  onSet,
  onClear,
  busy,
  muted,
  onToggleAudio
}) {
  const frameRef = useRef(null);
  const [reload, setReload] = useState(0);
  const wasMuted = useRef(muted);

  useEffect(() => {
    if (!slot || wasMuted.current === muted) return;
    wasMuted.current = muted;
    if (slot.kind === 'youtube') {
      const send = () => {
        const win = frameRef.current?.contentWindow;
        if (!win) return;
        win.postMessage(
          JSON.stringify({ event: 'command', func: muted ? 'mute' : 'unMute', args: [] }),
          '*'
        );
      };
      send();
      // El reproductor puede no estar listo en el primer gesto: se repite.
      const retry = window.setTimeout(send, 700);
      return () => window.clearTimeout(retry);
    }
    if (slot.kind === 'kick') {
      // Sin API en Kick: se recarga dentro del clic, así el navegador todavía
      // tiene la activación del usuario y deja sonar el autoplay.
      setReload(value => value + 1);
    }
  }, [muted, slot?.kind, slot?.ref]);

  return (
    <div className={`evscreen${slot ? '' : ' evscreen--empty'}`}>
      <div className="evscreen__media">
      <Psalm91 />
      {slot ? (
        slot.kind === 'twitch' ? (
          <TwitchMedia channel={slot.ref} host={host} muted={muted} />
        ) : (
          <iframe
            key={`${slot.kind}:${slot.ref}:${reload}`}
            ref={frameRef}
            className="evscreen__frame"
            src={playerSrc(slot, host, muted)}
            title={`Pantalla ${index + 1}`}
            allow="autoplay; fullscreen; encrypted-media; picture-in-picture; clipboard-write"
            allowFullScreen
            referrerPolicy="strict-origin-when-cross-origin"
          />
        )
      ) : (
        <div className="evscreen__placeholder">
          <Radio size={22} />
          <span>Pantalla {index + 1} libre</span>
          <small>Pega un enlace de YouTube, Twitch o Kick</small>
        </div>
      )}
      <span className="evscreen__tag">
        {slot ? SOURCE_LABEL[slot.kind] || slot.kind : `Pantalla ${index + 1}`}
      </span>
      {slot ? (
        <button
          type="button"
          className={`evscreen__audio${muted ? '' : ' is-on'}`}
          onClick={() => onToggleAudio(index)}
          aria-pressed={!muted}
          title={
            slot.kind === 'kick'
              ? 'Kick no tiene API de sonido: su reproductor se recarga al cambiar el audio'
              : muted
                ? 'Activar el audio de esta pantalla'
                : 'Silenciar esta pantalla'
          }
        >
          {muted ? <VolumeX size={14} /> : <Volume2 size={14} />}
          {muted ? 'Activar audio' : 'Sonando'}
        </button>
      ) : null}
      </div>
      {editable ? (
        <form
          className="evscreen__editor"
          onSubmit={event => {
            event.preventDefault();
            onSet(index);
          }}
        >
          <input
            value={draft}
            placeholder="https://youtu.be/… · twitch.tv/canal · kick.com/canal"
            onChange={event => onDraft(index, event.target.value)}
          />
          <button type="submit" className="evbtn evbtn--small" disabled={busy}>
            Poner
          </button>
          {slot ? (
            <button
              type="button"
              className="evbtn evbtn--small evbtn--danger"
              onClick={() => onClear(index)}
              disabled={busy}
              aria-label={`Quitar pantalla ${index + 1}`}
            >
              <X size={13} />
            </button>
          ) : null}
        </form>
      ) : null}
    </div>
  );
}

export default function EventRoom({ eventId, onBack }) {
  const { user } = useAuth();
  const t = useT();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [drafts, setDrafts] = useState({});
  // Índice de la pantalla con sonido (null = todas silenciadas).
  const [audioSlot, setAudioSlot] = useState(null);
  const [copied, setCopied] = useState(false);
  const [slow, setSlow] = useState(0);
  const [minutes, setMinutes] = useState(10);
  const [query, setQuery] = useState('');
  const [author, setAuthor] = useState('');
  const [results, setResults] = useState(null);
  const aliveRef = useRef(true);

  const host = useMemo(() => (typeof window === 'undefined' ? '' : window.location.hostname), []);
  const event = data?.event || null;
  const isMod = Boolean(event?.is_owner);

  const load = useCallback(
    async quiet => {
      if (!eventId || !user) return;
      if (!quiet) setLoading(true);
      try {
        const next = await fetchEvent(eventId);
        if (!aliveRef.current) return;
        setData(next);
        setError('');
        setSlow(next.event?.slow || 0);
      } catch (caught) {
        if (!aliveRef.current) return;
        setError(
          caught.code === 'not_found'
            ? 'Ese evento no existe o el enlace está mal.'
            : caught.code === 'closed'
              ? 'El creador cerró este evento.'
              : caught.code === 'network'
                ? 'Sin conexión con Kinora. Revisa tu red y dale a Reintentar.'
                : caught.code === 'db_busy'
                  ? 'Kinora está ocupado ahora mismo. Dale a Reintentar.'
                  : caught.code === 'login_required'
                    ? 'Tu sesión caducó. Vuelve a entrar para abrir el evento.'
                    : String(caught.code || '').startsWith('http_')
                      ? 'El servidor no pudo abrir el evento. Dale a Reintentar.'
                      : caught.message
        );
      } finally {
        if (aliveRef.current) setLoading(false);
      }
    },
    [eventId, user?.id]
  );

  useEffect(() => {
    aliveRef.current = true;
    load();
    return () => {
      aliveRef.current = false;
    };
  }, [load]);

  // Si el dueño finaliza el evento, quien esté mirando se entera al instante
  // por el propio chat: el enlace ya no existe, así que no se puede recargar.
  useEffect(() => {
    const onClosed = () => {
      setData(null);
      setLoading(false);
      setError('El creador finalizó el evento. Este enlace ya no sirve.');
    };
    window.addEventListener('kinora:room-closed', onClosed);
    return () => window.removeEventListener('kinora:room-closed', onClosed);
  }, []);

  // El creador ve en vivo quién está conectado al chat para poder moderar.
  useEffect(() => {
    if (!isMod) return undefined;
    const timer = window.setInterval(() => load(true), 15000);
    return () => window.clearInterval(timer);
  }, [isMod, load]);

  const save = async patch => {
    if (!event || busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await updateEvent({ id: event.id, ...patch });
      setData(current => (current ? { ...current, event: { ...current.event, ...result.event } } : current));
    } catch (caught) {
      setError(
        caught.code === 'forbidden'
          ? 'Solo quien creó el evento elige el contenido de las pantallas.'
          : caught.message
      );
    } finally {
      setBusy(false);
    }
  };

  /* Cada pantalla conserva su hueco: vaciar la primera no mueve la segunda. */
  const slotsWith = (index, value) => {
    const total = Math.max(event.screens, index + 1);
    const slots = Array.from({ length: total }, (_unused, position) => event.slots?.[position] || null);
    slots[index] = value;
    return { slots, screens: total };
  };

  const setSlot = index => {
    const value = String(drafts[index] || '').trim();
    if (!value) return;
    // Se manda la URL cruda: el servidor la valida y decide si es YouTube,
    // Twitch o Kick (y descarta cualquier otro dominio).
    save(slotsWith(index, { url: value })).then(() => {
      setDrafts(current => ({ ...current, [index]: '' }));
    });
  };

  const clearSlot = index => {
    save(slotsWith(index, null));
  };

  const moderate = async payload => {
    if (!event) return;
    setBusy(true);
    setError('');
    try {
      const result = await moderateEvent({ id: event.id, ...payload });
      if (payload.action === 'search') setResults(result.messages || []);
      await load(true);
    } catch (caught) {
      setError(caught.code === 'forbidden' ? 'Solo el creador puede moderar.' : caught.message);
    } finally {
      setBusy(false);
    }
  };

  if (!user) {
    return (
      <main className="events view" data-view="event">
        <div className="shell events__shell">
          <section className="events__card events__gate">
            <Lock size={26} />
            <h1>Evento privado</h1>
            <p>Este evento es solo para cuentas de Kinora. Inicia sesión para entrar al chat y la voz.</p>
            <button
              type="button"
              className="evbtn evbtn--primary"
              onClick={() => window.dispatchEvent(new Event('kinora:login'))}
            >
              <LogIn size={15} /> {t('auth.login')}
            </button>
          </section>
        </div>
      </main>
    );
  }

  if (loading && !event) {
    return (
      <main className="events view" data-view="event">
        <div className="shell events__shell events__loading">
          <Loader2 className="spin" size={22} /> Cargando evento…
        </div>
      </main>
    );
  }

  if (!event) {
    return (
      <main className="events view" data-view="event">
        <div className="shell events__shell">
          <section className="events__card events__gate">
            <Lock size={24} />
            <h1>No se puede abrir</h1>
            <p>{error || 'El evento no existe o ya terminó.'}</p>
            <div className="events__gate-actions">
              <button
                type="button"
                className="evbtn evbtn--primary"
                onClick={() => load()}
                disabled={loading}
              >
                {loading ? <Loader2 size={14} className="spin" /> : <RefreshCw size={14} />} Reintentar
              </button>
              <button type="button" className="evbtn evbtn--ghost" onClick={onBack}>
                <ArrowLeft size={14} /> Volver
              </button>
            </div>
          </section>
        </div>
      </main>
    );
  }

  const slots = Array.from({ length: event.screens }, (_value, index) => event.slots?.[index] || null);
  const banned = (event.mods || []).filter(mod => mod.kind === 'ban');
  const muted = (event.mods || []).filter(mod => mod.kind === 'mute');
  const nameOf = new Map((event.members || []).map(member => [member.uid, member.name]));

  return (
    <main className="events events--room view" data-view="event">
      <div className="shell events__shell events__shell--wide">
        <header className="eventroom__head">
          <div className="eventroom__titles">
            <h1>{event.title}</h1>
            <p className="events__meta">
              {event.description ? `${event.description} · ` : ''}
              {event.screens} pantalla{event.screens === 1 ? '' : 's'}
              {slow ? ` · modo lento ${slow}s` : ''}
            </p>
          </div>
        </header>

        {error ? <p className="events__error">{error}</p> : null}

        {/* La barra de pantallas va sobre las dos columnas: así el escenario y
            el chat empiezan a la misma altura. */}
        <div className="eventroom__toolbar">
          {isMod ? (
            <>
              <span className="eventroom__toolbar-label">
                <LayoutTemplate size={13} /> Pantallas
              </span>
              {LAYOUTS.map(n => (
                <button
                  key={n}
                  type="button"
                  className={`evbtn evbtn--small${event.screens === n ? ' is-active' : ''}`}
                  onClick={() => save({ screens: n })}
                  disabled={busy}
                >
                  {n}
                </button>
              ))}
            </>
          ) : null}
          <div className="eventroom__toolbar-right">
            <button
              type="button"
              className={`evbtn evbtn--small evbtn--ghost${copied ? ' is-copied' : ''}`}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(inviteUrl(event));
                  setCopied(true);
                  window.setTimeout(() => setCopied(false), 2000);
                } catch {
                  window.prompt('Enlace de invitación', inviteUrl(event));
                }
              }}
            >
              {copied ? <Check size={13} /> : <Link2 size={13} />}
              {copied ? 'Copiado' : 'Invitar'}
            </button>
            {isMod ? (
              <button
                type="button"
                className="evbtn evbtn--small evbtn--danger"
                onClick={async () => {
                  const ok = window.confirm(
                    '¿Finalizar el evento?\n\nSe quema el enlace de invitación: nadie más podrá entrar, se cierran el chat y la voz para todos y no se puede deshacer.'
                  );
                  if (!ok) return;
                  setBusy(true);
                  setError('');
                  try {
                    await endEvent(event.id);
                    onBack && onBack();
                  } catch (caught) {
                    setError(caught.code === 'forbidden' ? 'Solo quien creó el evento puede finalizarlo.' : 'No se pudo finalizar el evento. Inténtalo otra vez.');
                    setBusy(false);
                  }
                }}
                disabled={busy}
              >
                <Flame size={13} /> Finalizar evento
              </button>
            ) : null}
          </div>
        </div>

        <div className="eventroom__body">
          <section className="eventroom__stage">
            <div className={`eventroom__screens is-${event.screens}`}>
              {slots.map((slot, index) => (
                <Screen
                  key={index}
                  index={index}
                  slot={slot}
                  host={host}
                  editable={isMod}
                  busy={busy}
                  draft={drafts[index] || ''}
                  onDraft={(key, value) => setDrafts(current => ({ ...current, [key]: value }))}
                  onSet={setSlot}
                  onClear={clearSlot}
                  muted={audioSlot !== index}
                  onToggleAudio={position =>
                    setAudioSlot(current => (current === position ? null : position))
                  }
                />
              ))}
            </div>

            {isMod ? (
              <details className="eventroom__modpanel" open>
                <summary>
                  <Shield size={14} /> Moderación
                  <span className="events__meta">
                    {' '}
                    · {banned.length} baneado{banned.length === 1 ? '' : 's'} · {muted.length} en
                    silencio
                  </span>
                </summary>

                <div className="eventroom__modrow">
                  <label>
                    Modo lento
                    <select
                      value={slow}
                      onChange={async event2 => {
                        const seconds = Number(event2.target.value);
                        setSlow(seconds);
                        await moderate({ action: 'slow', seconds });
                      }}
                      disabled={busy}
                    >
                      {SLOW_MODES.map(seconds => (
                        <option key={seconds} value={seconds}>
                          {seconds ? `${seconds}s` : 'Desactivado'}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Silencio
                    <select value={minutes} onChange={event2 => setMinutes(Number(event2.target.value))}>
                      {MINUTES.map(value => (
                        <option key={value} value={value}>
                          {value >= 60 ? `${value / 60} h` : `${value} min`}
                        </option>
                      ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    className="evbtn evbtn--small"
                    onClick={() => moderate({ action: 'members' })}
                    disabled={busy}
                  >
                    <RefreshCw size={13} /> Quién está
                  </button>
                </div>

                <ul className="eventroom__members">
                  {(event.members || []).length ? (
                    event.members.map(member => (
                      <li key={member.uid}>
                        <span className="eventroom__member-name">
                          {member.voice ? <Volume2 size={13} /> : <MicOff size={13} />}
                          {member.name}
                        </span>
                        <span className="eventroom__member-actions">
                          <button
                            type="button"
                            className="evbtn evbtn--small"
                            onClick={() =>
                              moderate({ action: 'mute', uid: member.uid, minutes })
                            }
                            disabled={busy}
                          >
                            <MicOff size={12} /> {minutes} min
                          </button>
                          <button
                            type="button"
                            className="evbtn evbtn--small evbtn--danger"
                            onClick={() => moderate({ action: 'ban', uid: member.uid })}
                            disabled={busy}
                          >
                            <Ban size={12} /> Banear
                          </button>
                        </span>
                      </li>
                    ))
                  ) : (
                    <li className="events__hint">Nadie conectado al chat de este evento todavía.</li>
                  )}
                </ul>

                {(event.mods || []).length ? (
                  <div className="eventroom__mods">
                    {event.mods.map(mod => (
                      <span key={`${mod.uid}-${mod.kind}`} className="eventroom__mod-chip">
                        {mod.kind === 'ban' ? 'Baneado' : 'Silenciado'}:{' '}
                        {nameOf.get(mod.uid) || mod.uid.slice(0, 6)}
                        <button
                          type="button"
                          className="eventroom__mod-x"
                          onClick={() =>
                            moderate({
                              action: mod.kind === 'ban' ? 'unban' : 'unmute',
                              uid: mod.uid
                            })
                          }
                          aria-label="Quitar sanción"
                        >
                          <X size={11} />
                        </button>
                      </span>
                    ))}
                  </div>
                ) : null}

                <form
                  className="eventroom__search"
                  onSubmit={event2 => {
                    event2.preventDefault();
                    moderate({ action: 'search', q: query, author });
                  }}
                >
                  <input
                    value={query}
                    placeholder="Buscar texto…"
                    onChange={event2 => setQuery(event2.target.value)}
                  />
                  <input
                    value={author}
                    placeholder="De usuario"
                    onChange={event2 => setAuthor(event2.target.value)}
                  />
                  <button type="submit" className="evbtn evbtn--small" disabled={busy}>
                    <Search size={13} /> Buscar
                  </button>
                </form>
                {results ? (
                  <ul className="eventroom__results">
                    {results.length ? (
                      results.map((message, index) => (
                        <li key={`${message.ts}-${index}`}>
                          <strong>{message.name}</strong>
                          <span>{message.text}</span>
                        </li>
                      ))
                    ) : (
                      <li className="events__hint">Sin resultados.</li>
                    )}
                  </ul>
                ) : null}
              </details>
            ) : (
              <p className="events__hint eventroom__hint">
                <Grid2x2 size={13} /> El creador elige qué se ve en cada pantalla.
              </p>
            )}
          </section>

          <aside className="eventroom__chat">
            <ChatPanel
              room={event.room}
              kind="tv"
              refId={event.id}
              title={event.title}
              base={event.path}
              compact
              showShare={false}
            />
          </aside>
        </div>
      </div>
    </main>
  );
}
