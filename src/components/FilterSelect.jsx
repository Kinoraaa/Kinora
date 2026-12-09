import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';
import './FilterSelect.css';

/**
 * Desplegable de filtro: mismo lenguaje visual que los menús de idioma
 * (cristal oscuro, filas con hover y tick en la opción activa).
 * Se reutiliza en los filtros de colección y en Configuración.
 */
export default function FilterSelect({
  label,
  value,
  options,
  onChange,
  anyLabel,
  disabled = false,
  className = '',
  portal = false
}) {
  const [open, setOpen] = useState(false);
  const [dropUp, setDropUp] = useState(false);
  const [rect, setRect] = useState(null);
  const rootRef = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);
  const menuId = useId();
  const typeAhead = useRef({ text: '', time: 0 });

  useEffect(() => {
    if (!open) return undefined;
    const menu = menuRef.current;
    const selectedOption = menu?.querySelector('[aria-selected="true"]');
    selectedOption?.focus({ preventScroll: true });
    if (selectedOption) menu.scrollTop = Math.max(0, selectedOption.offsetTop - menu.clientHeight / 2);
    const onDown = event => {
      if (!rootRef.current?.contains(event.target) && !menuRef.current?.contains(event.target)) {
        setOpen(false);
      }
    };
    const onKey = event => {
      if (event.key === 'Escape' && (menu?.contains(event.target) || rootRef.current?.contains(event.target))) {
        event.preventDefault();
        setOpen(false);
        buttonRef.current?.focus({ preventScroll: true });
      }
    };
    // Un menú con posición fija se descoloca al hacer scroll: se cierra, salvo
    // que el scroll sea dentro del propio menú (ej. la lista de idiomas).
    const onScroll = event => {
      if (!menuRef.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    if (portal) window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
      if (portal) window.removeEventListener('scroll', onScroll, true);
    };
  }, [open, portal]);

  const selected = options.find(option => option.value === value);

  const toggle = () => {
    // En Configuración el último desplegable queda pegado al borde inferior:
    // si no cabe debajo, se abre hacia arriba en vez de quedar recortado.
    if (!open) {
      typeAhead.current = { text: '', time: 0 };
      const button = buttonRef.current || rootRef.current;
      if (button) {
        const box = button.getBoundingClientRect();
        const below = window.innerHeight - box.bottom;
        setDropUp(below < 260 && box.top > below);
        if (portal) setRect({ top: box.top, bottom: box.bottom, left: box.left, width: box.width });
      }
    }
    setOpen(current => !current);
  };

  const pick = next => {
    onChange(next);
    setOpen(false);
    buttonRef.current?.focus({ preventScroll: true });
  };

  const navigate = event => {
    if (['Enter', ' ', 'OK', 'Select'].includes(event.key) || event.keyCode === 13) {
      event.preventDefault();
      if (!event.repeat) document.activeElement?.click();
      return;
    }
    if (event.key === 'Tab') {
      setOpen(false);
      buttonRef.current?.focus({ preventScroll: true });
      return;
    }
    const items = [...event.currentTarget.querySelectorAll('[role="option"]')];
    const index = items.indexOf(document.activeElement);
    let next;
    switch (event.key) {
      case 'ArrowDown': next = items[Math.min(index + 1, items.length - 1)]; break;
      case 'ArrowUp': next = items[Math.max(0, index - 1)]; break;
      case 'Home': next = items[0]; break;
      case 'End': next = items[items.length - 1]; break;
      default: {
        if (event.key.length !== 1 || event.key === ' ' || event.ctrlKey || event.metaKey || event.altKey) return;
        const normalize = text => text.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
        const time = Date.now();
        const key = normalize(event.key);
        const text = time - typeAhead.current.time < 600 ? typeAhead.current.text + key : key;
        typeAhead.current = { text, time };
        const candidates = [...items.slice(index + 1), ...items.slice(0, index + 1)];
        next = candidates.find(item => normalize(item.textContent).startsWith(text));
      }
    }
    if (next) {
      event.preventDefault();
      next.focus();
    }
  };

  const portalStyle = portal && rect ? {
    left: rect.left,
    width: rect.width,
    maxHeight: Math.min(244, Math.max(0, (dropUp ? rect.top : window.innerHeight - rect.bottom) - 12)),
    ...(dropUp ? { top: 'auto', bottom: window.innerHeight - rect.top + 6 } : { top: rect.bottom + 6 })
  } : undefined;

  const menu = (
    <div
      ref={menuRef}
      id={menuId}
      className={`browse__select-menu${portal ? ' browse__select-menu--fixed' : ''}`}
      style={portalStyle}
      role="listbox"
      aria-label={label}
      onKeyDown={navigate}
    >
      <button
        type="button"
        role="option"
        tabIndex={-1}
        aria-selected={!value}
        className={`browse__select-opt${!value ? ' is-on' : ''}`}
        onClick={() => pick('')}
      >
        <span>{anyLabel}</span>
        {!value ? <Check size={13} aria-hidden /> : null}
      </button>
      {options.map(option => (
        <button
          key={option.value}
          type="button"
          role="option"
          tabIndex={-1}
          aria-selected={option.value === value}
          className={`browse__select-opt${option.value === value ? ' is-on' : ''}`}
          onClick={() => pick(option.value)}
        >
          <span>{option.label}</span>
          {option.value === value ? <Check size={13} aria-hidden /> : null}
        </button>
      ))}
    </div>
  );

  return (
    <div
      className={`browse__select${open ? ' is-open' : ''}${dropUp ? ' is-up' : ''}${className ? ` ${className}` : ''}`}
      ref={rootRef}
    >
      <span className="browse__select-label">{label}</span>
      <button
        type="button"
        ref={buttonRef}
        className="browse__select-btn"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        data-tv-back=""
        aria-label={label}
        aria-describedby={`${menuId}-value`}
        disabled={disabled}
        onClick={toggle}
      >
        <span className="browse__select-value" id={`${menuId}-value`}>{selected ? selected.label : anyLabel}</span>
        <ChevronDown size={14} className="browse__select-caret" aria-hidden />
      </button>

      {open ? (portal ? createPortal(menu, document.body) : menu) : null}
    </div>
  );
}
