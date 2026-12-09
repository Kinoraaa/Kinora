import { useEffect, useState } from 'react';
import { Calendar, Check, Link2, Lock, LogIn, Plus, Radio, Trash2, Users } from 'lucide-react';
import { fetchEvents, createEvent, inviteUrl, setEventAccess } from '../lib/events';
import { useAuth } from '../lib/auth';
import { useT } from '../i18n';
import './Events.css';

function whenOf(startsAt) {
  if (!startsAt) return 'Sin fecha';
  try {
    return new Date(startsAt * 1000).toLocaleString([], {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit'
    });
  } catch {
    return 'Sin fecha';
  }
}

function CopyButton({ value, label = 'Copiar enlace' }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={`evbtn evbtn--ghost${copied ? ' is-copied' : ''}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 2000);
        } catch {
          window.prompt(label, value);
        }
      }}
    >
      {copied ? <Check size={14} /> : <Link2 size={14} />}
      {copied ? 'Copiado' : label}
    </button>
  );
}

export default function EventsView({ onOpenEvent }) {
  const { user } = useAuth();
  const t = useT();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [form, setForm] = useState({ title: '', description: '', starts_at: '', screens: 1 });
  const [busy, setBusy] = useState(false);
  const [ident, setIdent] = useState('');

  useEffect(() => {
    if (!user) {
      setLoading(false);
      return undefined;
    }
    let alive = true;
    setLoading(true);
    fetchEvents()
      .then(next => alive && setData(next))
      .catch(caught => alive && setError(caught.message))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [user?.id]);

  const events = data?.events || [];
  const full = events.length >= 60;

  const submit = async event => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await createEvent({
        title: form.title,
        description: form.description,
        starts_at: form.starts_at ? Math.floor(new Date(form.starts_at).getTime() / 1000) : 0,
        screens: Number(form.screens) || 1
      });
      setForm({ title: '', description: '', starts_at: '', screens: form.screens });
      const id = result?.event?.id;
      if (id && onOpenEvent) onOpenEvent(id);
      else {
        const next = await fetchEvents();
        setData(next);
      }
    } catch (caught) {
      setError(
        caught.code === 'forbidden'
          ? 'Tu cuenta no tiene permiso para crear eventos.'
          : caught.code === 'db_busy'
            ? 'Kinora está ocupado ahora mismo. Reintenta en unos segundos.'
            : caught.code === 'login_required'
              ? 'Tu sesión caducó. Vuelve a entrar para crear el evento.'
              : String(caught.code || '').startsWith('http_')
                ? 'El servidor no pudo crear el evento. Reintenta en unos segundos.'
                : caught.message
      );
    } finally {
      setBusy(false);
    }
  };

  const applyAccess = async action => {
    setBusy(true);
    setError('');
    try {
      const result = await setEventAccess({ action, ident });
      setData(current => (current ? { ...current, grants: result.grants || [] } : current));
      if (action === 'add') setIdent('');
    } catch (caught) {
      setError(
        caught.code === 'bad_ident'
          ? 'Escribe un correo de Google o un id de Discord válido.'
          : caught.message
      );
    } finally {
      setBusy(false);
    }
  };

  if (!user) {
    return (
      <main className="events view" data-view="events">
        <div className="shell events__shell">
          <section className="events__gate">
            <Lock size={26} />
            <h1>Eventos</h1>
            <p>
              Esta sección es solo para cuentas con permiso. Entra con la misma cuenta de Google o
              Discord con la que te dieron acceso.
            </p>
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

  return (
    <main className="events view" data-view="events">
      <div className="shell events__shell">
        <header className="events__head">
          <div>
            <p className="events__eyebrow">
              <Radio size={13} /> Directos con amigos
            </p>
            <h1>Eventos</h1>
            <p className="events__lead">
              Hasta cuatro streams a la vez con chat de texto y voz. Solo entran personas con sesión
              y compartes el evento con un enlace.
            </p>
          </div>
          {data?.is_owner ? (
            <span className="events__badge">
              <Users size={13} /> Dueño
            </span>
          ) : null}
        </header>

        {error ? <p className="events__error">{error}</p> : null}
        {loading ? <p className="events__hint">Cargando…</p> : null}

        {!loading && data && !data.can_create ? (
          <section className="events__card events__gate">
            <Lock size={22} />
            <h2>Sin permiso todavía</h2>
            <p>
              Tu cuenta ({user.name}) no está en la lista. Pide que agreguen tu correo de Google o tu
              id de Discord a los permisos de Eventos.
            </p>
            {data.is_owner === false && data.owners_configured === false ? (
              <p className="events__hint">
                Falta configurar <code>KINORA_EVENT_OWNERS</code> en el servidor: nadie puede repartir
                permisos hasta entonces.
              </p>
            ) : null}
          </section>
        ) : null}

        {data?.can_create ? (
          <div className="events__grid">
            <section className="events__card">
              <h2>
                <Plus size={16} /> Crear evento
              </h2>
              <form className="events__form" onSubmit={submit}>
                <label>
                  Nombre
                  <input
                    value={form.title}
                    maxLength={90}
                    placeholder="Maratón de terror"
                    onChange={event => setForm(current => ({ ...current, title: event.target.value }))}
                    required
                  />
                </label>
                <label>
                  Descripción
                  <textarea
                    value={form.description}
                    maxLength={600}
                    rows={2}
                    placeholder="Qué vamos a ver y con quién"
                    onChange={event =>
                      setForm(current => ({ ...current, description: event.target.value }))
                    }
                  />
                </label>
                <div className="events__row">
                  <label>
                    <Calendar size={12} /> Fecha y hora
                    <input
                      type="datetime-local"
                      value={form.starts_at}
                      onChange={event =>
                        setForm(current => ({ ...current, starts_at: event.target.value }))
                      }
                    />
                  </label>
                  <label>
                    Pantallas
                    <select
                      value={form.screens}
                      onChange={event =>
                        setForm(current => ({ ...current, screens: Number(event.target.value) }))
                      }
                    >
                      {[1, 2, 3, 4].map(n => (
                        <option key={n} value={n}>
                          {n}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <button type="submit" className="evbtn evbtn--primary" disabled={busy}>
                  {busy ? 'Creando…' : 'Crear evento'}
                </button>
              </form>
            </section>

            <section className="events__card">
              <h2>Mis eventos</h2>
              {events.length ? (
                <ul className="events__list">
                  {events.map(item => (
                    <li key={item.id}>
                      <div>
                        <strong>{item.title}</strong>
                        <span className="events__meta">
                          {whenOf(item.starts_at)} · {item.screens} pantalla
                          {item.screens === 1 ? '' : 's'}
                          {item.closed ? ' · cerrado' : ''}
                        </span>
                      </div>
                      <div className="events__actions">
                        <button
                          type="button"
                          className="evbtn evbtn--ghost"
                          onClick={() => onOpenEvent && onOpenEvent(item.id)}
                        >
                          Abrir
                        </button>
                        <CopyButton value={inviteUrl(item)} />
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="events__hint">Todavía no hay eventos. Crea el primero.</p>
              )}
              {full ? <p className="events__hint">Se muestran los últimos 60 eventos.</p> : null}
            </section>
          </div>
        ) : null}

        {data?.is_owner ? (
          <section className="events__card events__access">
            <h2>
              <Users size={16} /> Quién puede crear eventos
            </h2>
            <p className="events__hint">
              Agrega el correo de Google o el id de Discord de cada persona. Se aplica la próxima vez
              que abra Eventos.
            </p>
            <div className="events__row events__row--access">
              <input
                value={ident}
                placeholder="correo@gmail.com o 123456789012345678"
                onChange={event => setIdent(event.target.value)}
              />
              <button
                type="button"
                className="evbtn evbtn--primary"
                disabled={busy || !ident.trim()}
                onClick={() => applyAccess('add')}
              >
                <Plus size={14} /> Dar permiso
              </button>
            </div>
            <ul className="events__list events__list--grants">
              {(data.grants || []).map(grant => (
                <li key={grant.ident}>
                  <div>
                    <strong>{grant.ident}</strong>
                    <span className="events__meta">
                      {grant.kind === 'google' ? 'Google' : 'Discord'}
                      {grant.resolved?.length
                        ? ` · ${grant.resolved.map(person => person.name).join(', ')}`
                        : ' · aún no ha entrado'}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="evbtn evbtn--danger"
                    onClick={() => {
                      setIdent(grant.ident);
                      applyAccess('remove');
                    }}
                  >
                    <Trash2 size={14} /> Quitar
                  </button>
                </li>
              ))}
              {!(data.grants || []).length ? (
                <li className="events__hint">Nadie más tiene permiso.</li>
              ) : null}
            </ul>
          </section>
        ) : null}
      </div>
    </main>
  );
}
