import { useEffect, useRef, useState } from 'react';
import { Search, X } from 'lucide-react';
import { useAuth } from '../lib/auth';
import './GifPicker.css';

const ID_RE = /^[A-Za-z0-9]{5,40}$/;

/** Solo ids validados: nunca se pinta una URL que venga del servidor o de otro usuario. */
export const gifUrl = (id, size = '200w') =>
  ID_RE.test(String(id || '')) ? `https://media.giphy.com/media/${id}/${size}.webp` : '';

export function GifImage({ id, className = '', alt = 'GIF' }) {
  const src = gifUrl(id);
  if (!src) return null;
  return (
    <img
      className={`gif-image ${className}`}
      src={src}
      alt={alt}
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
    />
  );
}

let probe = null;
/** Pregunta una vez si el servidor tiene GIFs configurados. Sin sesión siempre diría que no. */
export function useGifsEnabled() {
  const { user } = useAuth();
  const signedIn = Boolean(user?.id);
  const [enabled, setEnabled] = useState(false);
  useEffect(() => {
    if (!signedIn) {
      setEnabled(false);
      return undefined;
    }
    probe ||= fetch('/api/gifs?q=', { credentials: 'same-origin' })
      .then(res => res.ok)
      .catch(() => false)
      .then(ok => {
        if (!ok) window.setTimeout(() => (probe = null), 0);
        return ok;
      });
    let alive = true;
    probe.then(ok => alive && setEnabled(ok));
    return () => {
      alive = false;
    };
  }, [signedIn]);
  return enabled;
}

export default function GifPicker({ onPick, onClose, labels = {}, lang = 'es', previewUrl = null }) {
  const preview = previewUrl || (id => gifUrl(id, '200w_d'));
  const [query, setQuery] = useState('');
  const [items, setItems] = useState([]);
  const [state, setState] = useState('loading');
  const rootRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    inputRef.current?.focus();
    const onDown = event => {
      if (!rootRef.current?.contains(event.target)) onClose?.();
    };
    const onKey = event => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      onClose?.();
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  useEffect(() => {
    let alive = true;
    setState('loading');
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ q: query.trim(), lang });
      fetch(`/api/gifs?${params}`, { credentials: 'same-origin' })
        .then(res => (res.ok ? res.json() : Promise.reject()))
        .then(data => {
          if (!alive) return;
          const list = (data.items || []).filter(item => ID_RE.test(item.id));
          setItems(list);
          setState(list.length ? 'ready' : 'empty');
        })
        .catch(() => alive && setState('error'));
    }, query ? 300 : 0);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [query, lang]);

  return (
    <div className="gif-picker" ref={rootRef} role="dialog" aria-label="GIF">
      <div className="gif-picker__head">
        <Search size={14} aria-hidden="true" />
        <input
          ref={inputRef}
          type="search"
          value={query}
          maxLength={50}
          placeholder={labels.search || 'Buscar GIFs'}
          onChange={event => setQuery(event.target.value)}
        />
        <button type="button" onClick={onClose} aria-label={labels.close || 'Cerrar'}>
          <X size={14} />
        </button>
      </div>
      <div className="gif-picker__grid">
        {state === 'ready' ? (
          // Las columnas van en un hijo sin alto fijo: si no, el navegador las
          // desborda hacia el lado en vez de dejar que el contenedor haga scroll.
          <div className="gif-picker__cols">
            {items.map(item => (
              <button
                key={item.id}
                type="button"
                title={item.title}
                style={{ aspectRatio: `${item.w} / ${item.h}` }}
                onClick={() => onPick(item.id)}
              >
                <img src={preview(item.id)} alt={item.title || 'GIF'} loading="lazy" referrerPolicy="no-referrer" />
              </button>
            ))}
          </div>
        ) : null}
        {state !== 'ready' ? (
          <p className="gif-picker__state">
            {state === 'loading' ? labels.loading || '…' : state === 'empty' ? labels.empty || '—' : labels.error || ':('}
          </p>
        ) : null}
      </div>
      <span className="gif-picker__brand">Powered by GIPHY</span>
    </div>
  );
}
