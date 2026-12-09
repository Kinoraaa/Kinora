import { useCallback, useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { Ban, Copy, Flame, IdCard, Loader2, RefreshCw, Search, ShieldOff, Sparkles, UserRound } from 'lucide-react';
import { useT } from '../i18n';
import ProfilePanel from './ProfilePanel';
import './ModerationPanel.css';

const HOURS = [
  { value: 1, label: '1 h' },
  { value: 24, label: '24 h' },
  { value: 24 * 7, label: '7 días' },
  { value: 0, label: 'Para siempre' }
];

const day = ts => {
  if (!ts) return '—';
  const d = new Date(Number(ts) * 1000);
  return d.toLocaleDateString('es', { day: '2-digit', month: 'short', year: 'numeric' });
};

const when = ts => {
  if (!ts) return 'nunca';
  const diff = Date.now() / 1000 - Number(ts);
  if (diff < 90) return 'hace un momento';
  if (diff < 3600) return `hace ${Math.round(diff / 60)} min`;
  if (diff < 86400) return `hace ${Math.round(diff / 3600)} h`;
  return `hace ${Math.round(diff / 86400)} d`;
};

const provider = id => String(id || '').split(':')[0] || 'cuenta';

/** Panel de usuarios: quién existe, quién está en línea y a quién banear por IP. */
export default function AdminUsers() {
  const t = useT();
  const [q, setQ] = useState('');
  const [query, setQuery] = useState('');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [detail, setDetail] = useState(null);
  const [hours, setHours] = useState(24);
  const [profile, setProfile] = useState(null);
  const [copied, setCopied] = useState('');

  useEffect(() => {
    const timer = setTimeout(() => setQuery(q.trim()), 300);
    return () => clearTimeout(timer);
  }, [q]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const params = new URLSearchParams({ q: query, offset: '0' });
      const res = await fetch(`/api/admin/users?${params}`, { credentials: 'same-origin', cache: 'no-store' });
      const body = await res.json().catch(() => ({}));
      if (!res.ok || !body.ok) throw new Error(body.error || 'load');
      setData(body);
    } catch (caught) {
      setError(caught.message === 'forbidden' ? 'Solo el administrador puede ver los usuarios.' : 'No se pudo cargar la lista.');
    } finally {
      setLoading(false);
    }
  }, [query]);

  useEffect(() => {
    load();
  }, [load]);

  const online = data?.online || [];
  const bans = data?.bans || [];
  const onlineSet = useMemo(() => new Set(online.map(u => u.uid)), [online]);

  const act = async (action, key, fields) => {
    if (busy) return;
    const changesEffects = action === 'set_profile_effects_access';
    setBusy(`${action}:${key}`);
    setError('');
    try {
      const res = await fetch('/api/admin/users', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, ...fields })
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok || !body.ok) throw new Error(body.error || 'action');
      if (changesEffects) {
        setData(current => current && {
          ...current,
          users: current.users.map(user => user.id === body.uid
            ? { ...user, profile_effects_access: body.profile_effects_access }
            : user)
        });
      } else {
        await load();
      }
    } catch {
      setError(changesEffects ? t('mod.effectsError')
        : action === 'ban_ip' ? 'No se pudo banear esa IP.' : 'No se pudo quitar el baneo.');
    } finally {
      setBusy('');
    }
  };

  const actOnIp = (action, ip) => act(action, ip, { ip, hours });

  const copy = async text => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(text);
      window.setTimeout(() => setCopied(''), 1500);
    } catch {
      setError('El navegador no dejó copiar.');
    }
  };

  const users = data?.users || [];

  return (
    <div className="mod__admin">
      <div className="mod__adminbar">
        <span className="mod__adminstat">
          <UserRound size={13} /> <strong>{data?.total ?? 0}</strong> cuentas
        </span>
        <span className="mod__adminstat is-live">
          <span className="mod__dot" /> <strong>{online.length}</strong> en línea
        </span>
        <span className="mod__adminstat">
          <Ban size={13} /> <strong>{bans.length}</strong> IPs baneadas
        </span>
        <button type="button" className="mod__btn mod__btn--ghost" onClick={load} disabled={loading}>
          {loading ? <Loader2 size={14} className="mod__spin" /> : <RefreshCw size={14} />} Actualizar
        </button>
      </div>

      <label className="mod__search">
        <Search size={15} />
        <input
          type="search"
          value={q}
          maxLength={60}
          onChange={event => setQ(event.target.value)}
          placeholder="Buscar por nombre, correo, @alias o id…"
        />
      </label>

      {error ? <p className="mod__error" role="alert">{error}</p> : null}

      <ul className="mod__list">
        {users.map(user => {
          const live = onlineSet.has(user.id);
          const banned = Boolean(user.banned_ip);
          const effectsEnabled = user.profile_effects_access;
          const effectsLabel = t(effectsEnabled ? 'mod.revokeEffects' : 'mod.grantEffects');
          return (
            <li key={user.id} className={`mod__item mod__user${banned ? ' is-muted' : ''}`}>
              <div className="mod__meta">
                {user.avatar ? (
                  <img className="mod__avatar" src={user.avatar} alt="" loading="lazy" />
                ) : (
                  <span className="mod__avatar mod__avatar--empty">{(user.name || '?').slice(0, 1).toUpperCase()}</span>
                )}
                <div className="mod__who">
                  <strong>{user.name || user.id}</strong>
                  <span>
                    {user.email || 'sin correo'} · {provider(user.id)}
                  </span>
                </div>
                {live ? <span className="mod__chip is-live">en línea</span> : null}
                <span className="mod__time">{when(user.last_seen)}</span>
              </div>

              <div className="mod__where">
                <span className="mod__chip">{user.comments} comentarios</span>
                <span className="mod__chip">alta {day(user.account_created_at || user.created_at)}</span>
                {user.alias ? <span className="mod__chip">@{user.alias}</span> : null}
                <span className={`mod__chip${banned ? ' mod__chip--danger' : ''}`}>{user.ip || 'sin IP'}</span>
              </div>

              <div className="mod__actions">
                <button type="button" className="mod__btn mod__btn--primary" onClick={() => setProfile({ id: user.id })}>
                  <UserRound size={14} /> Ver perfil
                </button>
                <button type="button" className="mod__btn" onClick={() => setDetail(detail === user.id ? null : user.id)}>
                  <IdCard size={14} /> {detail === user.id ? 'Ocultar datos' : 'Datos'}
                </button>
                <button type="button" className="mod__btn" onClick={() => copy(user.id)}>
                  <Copy size={14} /> {copied === user.id ? 'Copiado' : 'Copiar id'}
                </button>
                {user.admin ? (
                  <span className="mod__chip">{t('mod.adminEffects')}</span>
                ) : (
                  <button
                    type="button"
                    className={`mod__btn${effectsEnabled ? ' is-on' : ''}`}
                    aria-label={`${effectsLabel} · ${user.name || user.id}`}
                    disabled={Boolean(busy) || loading}
                    onClick={() => act('set_profile_effects_access', user.id, { uid: user.id, enabled: !effectsEnabled })}
                  >
                    <Sparkles size={14} aria-hidden="true" /> {effectsLabel}
                  </button>
                )}
                {user.ip ? (
                  banned ? (
                    <button
                      type="button"
                      className="mod__btn"
                      disabled={busy === `unban_ip:${user.ip}`}
                      onClick={() => actOnIp('unban_ip', user.ip)}
                    >
                      <ShieldOff size={14} /> Quitar baneo
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="mod__btn mod__btn--danger"
                      disabled={busy === `ban_ip:${user.ip}`}
                      onClick={() => {
                        if (window.confirm(`¿Banear la IP ${user.ip}?\n\nSe bloquean página y API para esa IP. Elige la duración abajo.`)) {
                          actOnIp('ban_ip', user.ip);
                        }
                      }}
                    >
                      <Ban size={14} /> Banear IP
                    </button>
                  )
                ) : null}
              </div>

              {detail === user.id ? (
                <dl className="mod__dev">
                  <div>
                    <dt>ID</dt>
                    <dd>{user.id}</dd>
                  </div>
                  <div>
                    <dt>Correo</dt>
                    <dd>{user.email || '—'}</dd>
                  </div>
                  <div>
                    <dt>Proveedor</dt>
                    <dd>{provider(user.id)}</dd>
                  </div>
                  <div>
                    <dt>Cuenta creada</dt>
                    <dd>{day(user.account_created_at || user.created_at)}</dd>
                  </div>
                  <div>
                    <dt>Última actividad</dt>
                    <dd>{when(user.last_seen)}</dd>
                  </div>
                  <div>
                    <dt>IP</dt>
                    <dd>{user.ip || '—'}</dd>
                  </div>
                  <div>
                    <dt>Salas</dt>
                    <dd>{online.find(u => u.uid === user.id)?.rooms.join(', ') || '—'}</dd>
                  </div>
                </dl>
              ) : null}
            </li>
          );
        })}
        {loading ? (
          <li className="mod__state">
            <Loader2 size={18} className="mod__spin" />
          </li>
        ) : null}
        {!loading && !users.length ? <li className="mod__state">No hay cuentas con esa búsqueda.</li> : null}
      </ul>

      <section className="mod__bans">
        <div className="mod__banshead">
          <h3>
            <Flame size={14} /> IPs baneadas
          </h3>
          <label className="mod__hours">
            Duración
            <select value={hours} onChange={event => setHours(Number(event.target.value))}>
              {HOURS.map(h => (
                <option key={h.value} value={h.value}>
                  {h.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        {bans.length ? (
          <ul>
            {bans.map(item => (
              <li key={item.ip}>
                <code>{item.ip}</code>
                <span>{item.until ? `hasta ${new Date(item.until * 1000).toLocaleString('es')}` : 'para siempre'}</span>
                <span>{item.by ? `por ${item.by}` : ''}</span>
                <button
                  type="button"
                  className="mod__btn mod__btn--ghost"
                  disabled={busy === `unban_ip:${item.ip}`}
                  onClick={() => actOnIp('unban_ip', item.ip)}
                >
                  Quitar
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mod__state">Ninguna IP bloqueada.</p>
        )}
      </section>

      {profile
        ? createPortal(<ProfilePanel target={profile} onClose={() => setProfile(null)} />, document.body)
        : null}
    </div>
  );
}
