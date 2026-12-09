import { useEffect, useState } from 'react';
import { nameClass, nameStyle } from '../lib/profile';

const PREFIX_RE = /(?:^|[^\w@])@([A-Za-z0-9_.]{1,20})$/;

/**
 * Sugerencias de @usuario bajo un input/textarea. Lee el texto hasta el cursor
 * y, al elegir, reemplaza el @prefijo por el username completo.
 */
export default function MentionSuggest({ inputRef, value, onChange }) {
  const [items, setItems] = useState([]);
  const [active, setActive] = useState(0);
  const [query, setQuery] = useState('');

  useEffect(() => {
    const el = inputRef.current;
    const caret = el?.selectionStart ?? value.length;
    const match = PREFIX_RE.exec(value.slice(0, caret));
    setQuery(match ? match[1].toLowerCase() : '');
  }, [value, inputRef]);

  useEffect(() => {
    if (!query) {
      setItems([]);
      return undefined;
    }
    let alive = true;
    const timer = window.setTimeout(() => {
      fetch(`/api/users/search?q=${encodeURIComponent(query)}`, { credentials: 'same-origin', cache: 'no-store' })
        .then(res => (res.ok ? res.json() : null))
        .then(data => {
          if (!alive) return;
          setItems(Array.isArray(data?.items) ? data.items : []);
          setActive(0);
        })
        .catch(() => alive && setItems([]));
    }, 160);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [query]);

  const pick = item => {
    const el = inputRef.current;
    const caret = el?.selectionStart ?? value.length;
    const before = value.slice(0, caret).replace(/@[A-Za-z0-9_.]{1,20}$/, `@${item.username} `);
    const next = before + value.slice(caret);
    onChange(next);
    setItems([]);
    window.requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange?.(before.length, before.length);
    });
  };

  useEffect(() => {
    const el = inputRef.current;
    if (!el || !items.length) return undefined;
    const onKey = event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const step = event.key === 'ArrowDown' ? 1 : -1;
        setActive(current => (current + step + items.length) % items.length);
      } else if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault();
        event.stopImmediatePropagation();
        pick(items[active] || items[0]);
      } else if (event.key === 'Escape') {
        setItems([]);
      }
    };
    el.addEventListener('keydown', onKey, true);
    return () => el.removeEventListener('keydown', onKey, true);
  });

  if (!items.length) return null;
  return (
    <ul className="mention-suggest" role="listbox">
      {items.map((item, index) => (
        <li key={item.username}>
          <button
            type="button"
            role="option"
            aria-selected={index === active}
            className={index === active ? 'is-active' : ''}
            onMouseDown={event => {
              event.preventDefault();
              pick(item);
            }}
          >
            {item.avatar ? <img src={item.avatar} alt="" referrerPolicy="no-referrer" /> : <i>{item.name.slice(0, 1)}</i>}
            <strong className={nameClass(item.badge)} style={nameStyle(item.font)}>{item.name}</strong>
            <span>@{item.username}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
