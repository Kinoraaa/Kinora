'use client';

import { isValidElement, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { HugeiconsIcon } from '@hugeicons/react';
import { useT } from '../i18n';
import { UI_LANG_OPTIONS } from '../lib/audioLangs';
import { isVeryLimitedDevice } from '../lib/renderBudget';
import { useTvMode } from '../lib/tvMode';
import {
  ArrowDown01Icon,
  Attachment01Icon,
  Calendar03Icon,
  Cancel01Icon,
  ChartLineData01Icon,
  File02Icon,
  Globe02Icon,
  Mail01Icon,
  Mic01Icon,
  PlusSignIcon,
  Tick02Icon
} from '@hugeicons/core-free-icons';
import { easeInOutStrong, useReducedMotion } from '../lib/motionLite';
import SmartAvatar from './SmartAvatar';
import './PromptBar.css';

const ARROW_UP = [12, 4.5, 18.5, 11, 14.25, 11, 14.25, 19.5, 9.75, 19.5, 9.75, 11, 5.5, 11];
const SQUARE = [12, 6, 18, 6, 18, 12, 18, 18, 6, 18, 6, 12, 6, 6];
const LINE = 22;

const DEFAULT_SOURCES = [
  {
    key: 'files',
    name: 'Photos & files',
    description: 'Upload from this device',
    icon: Attachment01Icon,
    attach: true
  },
  { key: 'web', name: 'Web search', description: 'Live results', icon: Globe02Icon },
  { key: 'sales', name: 'Sales data', description: 'Revenue and churn', icon: ChartLineData01Icon },
  { key: 'docs', name: 'Documents', description: 'Specs, notes, briefs', icon: File02Icon },
  { key: 'mail', name: 'Mail', description: 'Read and draft mail', icon: Mail01Icon },
  { key: 'calendar', name: 'Calendar', description: 'Events and availability', icon: Calendar03Icon }
];
const DEFAULT_COMMANDS = [
  { key: 'summarize', name: '/summarize', description: 'Digest the thread so far' },
  { key: 'compare', name: '/compare', description: 'Two options side by side' },
  { key: 'draft', name: '/draft', description: 'Write a first version' },
  { key: 'explain', name: '/explain', description: 'A plain-language walkthrough' },
  { key: 'tasks', name: '/tasks', description: 'Turn this into a to-do list' }
];
const DEFAULT_MODELS = [
  { key: 'all', name: 'Todos', tag: 'Todo' },
  { key: 'movie', name: 'Película', tag: 'Cine' },
  { key: 'tv', name: 'Serie', tag: 'TV' },
  { key: 'anime', name: 'Anime', tag: 'Japón' }
];
// Idiomas del selector (UI + preferencia de audio/stream)
const DEFAULT_LANGS = UI_LANG_OPTIONS;

const mix = (a, b, t) => a + (b - a) * t;
const pathAt = (a, b, t) => {
  let d = '';
  for (let i = 0; i < a.length; i += 2) {
    d += `${i ? 'L' : 'M'}${mix(a[i], b[i], t).toFixed(2)} ${mix(a[i + 1], b[i + 1], t).toFixed(2)}`;
  }
  return `${d}Z`;
};

const parseToken = draft => {
  const m = /(^|\s)([@/])([\w-]*)$/.exec(draft);
  if (!m) return null;
  return { kind: m[2] === '@' ? 'at' : 'slash', query: m[3].toLowerCase(), start: m.index + m[1].length };
};

const renderIcon = (icon, size) =>
  isValidElement(icon) ? icon : <HugeiconsIcon icon={icon} size={size} strokeWidth={1.8} />;

function SendGlyph({ busy, morphDuration, squash, tilt }) {
  const reduce = useReducedMotion();
  const svgRef = useRef(null);
  const pathRef = useRef(null);
  const dir = useRef(busy ? 1 : -1);
  // Avance del cambio de flecha a cuadrado (0 → 1).
  const at = useRef(busy ? 1 : 0);

  useEffect(() => {
    const from = at.current;
    const target = busy ? 1 : 0;
    dir.current = busy ? 1 : -1;
    if (from === target) return undefined;
    const paint = v => {
      at.current = v;
      pathRef.current?.setAttribute('d', pathAt(ARROW_UP, SQUARE, v));
      const goo = reduce ? 0 : Math.sin(v * Math.PI);
      const sx = 1 - squash * goo;
      if (svgRef.current) {
        svgRef.current.style.transform = goo ? `rotate(${dir.current * tilt * goo}deg) scale(${sx}, ${1 / sx})` : '';
      }
    };
    if (reduce) {
      paint(target);
      return undefined;
    }
    let start = 0;
    let raf = requestAnimationFrame(function step(now) {
      start ||= now;
      const progress = Math.min(1, (now - start) / morphDuration);
      paint(progress < 1 ? from + (target - from) * easeInOutStrong(progress) : target);
      if (progress < 1) raf = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(raf);
  }, [busy, morphDuration, reduce, squash, tilt]);

  return (
    <svg
      ref={svgRef}
      className="prompt-bar__glyph"
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="currentColor"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinejoin="round"
    >
      <path ref={pathRef} d={pathAt(ARROW_UP, SQUARE, at.current)} />
    </svg>
  );
}

export default function PromptBar({
  placeholder = 'Ask anything',
  sources = DEFAULT_SOURCES,
  commands = DEFAULT_COMMANDS,
  models: modelsProp,
  defaultModel = '',
  audios: audiosProp,
  defaultAudio = '',
  langs = DEFAULT_LANGS,
  defaultLang = 'es-MX',
  lang: langProp,
  onLangChange,
  /** Modo inteligente: el botón solo aparece si se pasa onSmartChange. */
  smart = false,
  onSmartChange,
  collapsed = false,
  dropDown = false,
  busy = false,
  onSend,
  onStop,
  onAttach,
  onDictate,
  background = '#27272a',
  color = '#f5f5f5',
  menuBackground = '#323236',
  sparkColor = '#b39dff',
  sparkBoost = 1,
  width = 400,
  radius = 16,
  maxRows = 5,
  morphDuration = 240,
  squash = 0.12,
  tilt = 8,
  pressScale = 0.96,
  className = ''
}) {
  const t = useT();
  const { lite } = useTvMode();
  const models = useMemo(
    () =>
      modelsProp ?? [
        { key: 'all', name: t('common.all'), tag: t('audioTags.all') },
        { key: 'movie', name: t('home.movies'), tag: 'Cine' },
        { key: 'tv', name: t('home.series'), tag: 'TV' },
        { key: 'anime', name: 'Anime', tag: 'JP' }
      ],
    [modelsProp, t]
  );
  const audios = useMemo(
    () =>
      audiosProp ?? [
        { key: 'all', name: t('common.all'), tag: t('audioTags.all') },
        { key: 'sub', name: t('audio.sub'), tag: t('audioTags.sub') },
        { key: 'dub', name: t('audio.dub'), tag: t('audioTags.dub') }
      ],
    [audiosProp, t]
  );
  const reduce = useReducedMotion();
  const rootRef = useRef(null);
  const inputRef = useRef(null);
  const menuRef = useRef(null);
  const glowRef = useRef(null);
  const sparkRef = useRef(null);
  const typing = useRef({ energy: 0, strokes: 0 });
  const boost = useRef(sparkBoost);
  boost.current = sparkBoost;
  const rowRefs = useRef([]);
  const lastOpen = useRef(null);
  const programmatic = useRef(false);
  const dictation = useRef(0);
  const latest = useRef({});
  latest.current = { onSend, onStop, onAttach, onDictate };

  const [draft, setDraft] = useState('');
  const [attachments, setAttachments] = useState([]);
  const [modelKey, setModelKey] = useState(defaultModel);
  const [plusOpen, setPlusOpen] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [audioKey, setAudioKey] = useState(defaultAudio);
  const [audioOpen, setAudioOpen] = useState(false);
  const [langKey, setLangKey] = useState(langProp ?? defaultLang);
  const [langOpen, setLangOpen] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const [active, setActive] = useState(0);
  const [listening, setListening] = useState(false);
  const [pressed, setPressed] = useState(false);

  const model = models.find(m => m.key === modelKey) ?? models[0];
  const audio = audios.find(a => a.key === audioKey) ?? audios[0];
  const lang = langs.find(l => l.key === langKey) ?? langs[0] ?? null;
  const maxed = false; // sin modo "Max": el efecto de chispas queda inactivo
  const token = dismissed ? null : parseToken(draft);
  const open = plusOpen ? 'at' : (token?.kind ?? (modelOpen ? 'model' : audioOpen || langOpen ? 'audio' : null));
  const query = plusOpen ? '' : (token?.query ?? '');
  const list = useMemo(() => {
    if (open === 'at') return sources.filter(s => s.name.toLowerCase().includes(query));
    if (open === 'slash') return commands.filter(c => c.name.replace(/^\//, '').toLowerCase().startsWith(query));
    if (open === 'model') return models;
    if (open === 'audio') return langs;
    return [];
  }, [open, query, sources, commands, models, langs]);
  const cursor = Math.min(active, Math.max(0, list.length - 1));
  const canSend = draft.trim().length > 0 || attachments.length > 0;
  const armed = busy || canSend;
  // En modo compacto solo se ve el area de escritura; la barra de botones
  // se despliega al hacer clic en el campo.
  const toolsOpen = !collapsed || revealed;

  // El foco programatico (botones de la barra) no debe cerrar el menu que se
  // acaba de abrir; solo el foco real del usuario cierra los menus.
  const focusInput = () => {
    programmatic.current = true;
    inputRef.current?.focus({ preventScroll: true });
    programmatic.current = false;
  };
  const closeMenus = useCallback(() => {
    setPlusOpen(false);
    setModelOpen(false);
    setAudioOpen(false);
    setLangOpen(false);
  }, []);

  useEffect(() => {
    if (langProp) setLangKey(langProp);
  }, [langProp]);

  useLayoutEffect(() => {
    const glow = glowRef.current;
    if (!glow || !open) return;
    const row = rowRefs.current[cursor];
    if (!row) {
      glow.style.opacity = '0';
      return;
    }
    const fresh = lastOpen.current !== open;
    lastOpen.current = open;
    if (fresh) glow.style.transition = 'none';
    glow.style.top = `${row.offsetTop}px`;
    glow.style.height = `${row.offsetHeight}px`;
    glow.style.opacity = '1';

    // Con el menú limitado a cinco filas, el teclado debe poder llegar a
    // todas: se desplaza lo justo para dejar visible la fila activa.
    const menu = menuRef.current;
    if (menu) {
      const top = row.offsetTop;
      const bottom = top + row.offsetHeight;
      if (top < menu.scrollTop) menu.scrollTop = top;
      else if (bottom > menu.scrollTop + menu.clientHeight) {
        menu.scrollTop = bottom - menu.clientHeight;
      }
    }
    if (fresh) {
      void glow.offsetHeight;
      glow.style.transition = '';
    }
  }, [open, cursor, list]);
  useEffect(() => {
    if (!open) lastOpen.current = null;
  }, [open]);

  useEffect(() => {
    if (collapsed) setRevealed(false);
  }, [collapsed]);

  useEffect(() => {
    if (!collapsed || !revealed) return undefined;
    const onDown = e => {
      if (!rootRef.current?.contains(e.target)) setRevealed(false);
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [collapsed, revealed]);

  useEffect(() => {
    if (!plusOpen && !modelOpen && !audioOpen && !langOpen) return undefined;
    const onDown = e => {
      if (!rootRef.current?.contains(e.target)) closeMenus();
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [plusOpen, modelOpen, audioOpen, langOpen, closeMenus]);

  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = '0px';
    const max = LINE * maxRows;
    el.style.height = `${Math.min(el.scrollHeight, max)}px`;
    el.style.overflowY = el.scrollHeight > max ? 'auto' : 'hidden';
  }, [draft, maxRows]);

  useEffect(
    () => () => {
      dictation.current += 1;
    },
    []
  );

  useEffect(() => {
    const canvas = sparkRef.current;
    if (!maxed || reduce || !canvas || isVeryLimitedDevice()) return undefined;
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;
    typing.current.strokes = 0;
    let raf = 0;
    let visible = true;
    let last = performance.now();
    let w = 0;
    let h = 0;
    let due = 0;
    let speed = 1;
    let pulse = 0;
    const parts = [];
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      w = rect.width;
      h = rect.height;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    const spawn = burst => {
      parts.push({
        x: Math.random() * w,
        y: burst ? h * (0.2 + Math.random() * 0.8) : h + 3,
        r: 0.9 + Math.random() * 1.1,
        vy: -(7 + Math.random() * 9),
        sway: (Math.random() - 0.5) * 10,
        phase: Math.random() * Math.PI * 2,
        life: burst ? Math.random() * 1.2 : 0,
        span: 2.4 + Math.random() * 2.4
      });
    };
    const tick = now => {
      raf = 0;
      if (!visible || document.hidden) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const typed = typing.current;
      const gain = boost.current;
      typed.energy *= Math.exp(-dt / 0.8);
      pulse *= Math.exp(-dt / 0.16);
      if (typed.strokes > 0) {
        typed.strokes = 0;
        if (gain > 0) pulse = 1;
      }
      const energy = typed.energy * gain;
      speed += (1 + energy * 6 - speed) * (1 - Math.exp(-dt / 0.15));
      due += dt;
      while (due > 0.14) {
        due -= 0.14;
        if (parts.length < 30) spawn(false);
      }
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = sparkColor;
      ctx.shadowColor = sparkColor;
      ctx.shadowBlur = 6 + energy * 10 + pulse * 6;
      for (let i = parts.length - 1; i >= 0; i -= 1) {
        const p = parts[i];
        p.life += dt;
        if (p.life > p.span) {
          parts.splice(i, 1);
          continue;
        }
        const k = p.life / p.span;
        const twinkle = 0.7 + 0.3 * Math.sin((now / 160) * (1 + energy) + p.phase);
        p.y += p.vy * dt * speed;
        if (p.y < -4) {
          p.y = h + 3;
          p.x = Math.random() * w;
        }
        const edge = Math.min(1, Math.max(0, p.y / 14), Math.max(0, (h - p.y) / 14));
        ctx.globalAlpha = Math.min(1, Math.sin(k * Math.PI) * (0.9 + energy * 0.25) * twinkle) * edge;
        ctx.beginPath();
        ctx.arc(
          p.x + Math.sin((now / 900) * (1 + energy * 0.8) + p.phase) * p.sway,
          p.y,
          p.r * twinkle * (1 + energy * 0.35),
          0,
          Math.PI * 2
        );
        ctx.fill();
      }
      raf = requestAnimationFrame(tick);
    };
    resize();
    for (let i = 0; i < 26; i += 1) spawn(true);
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    const wake = () => {
      if (visible && !document.hidden && !raf) {
        last = performance.now();
        raf = requestAnimationFrame(tick);
      }
    };
    const observer = new IntersectionObserver(entries => {
      visible = entries.some(entry => entry.isIntersecting);
      wake();
    });
    observer.observe(canvas);
    document.addEventListener('visibilitychange', wake);
    wake();
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      observer.disconnect();
      document.removeEventListener('visibilitychange', wake);
      ctx.clearRect(0, 0, w, h);
    };
  }, [maxed, reduce, sparkColor, lite]);

  const pick = row => {
    if (open === 'audio' || langOpen) {
      // Selector unificado de idiomas (ya no all/sub/dub)
      if (row.key && (langs.some(l => l.key === row.key) || row.short)) {
        pickLang(row);
        return;
      }
      setLangOpen(false);
      setAudioOpen(false);
      focusInput();
      return;
    }
    if (open === 'model') {
      setModelKey(row.key);
      setModelOpen(false);
      focusInput();
      return;
    }
    const head = token ? draft.slice(0, token.start) : draft;
    if (row.attach) {
      setDraft(head);
      Promise.resolve(latest.current.onAttach?.()).then(files => {
        if (!files) return;
        setAttachments(a => [...a, ...(Array.isArray(files) ? files : [files])]);
      });
    } else if (open === 'at') {
      setDraft(`${head}@${row.name} `);
    } else {
      setDraft(`${head}${row.name} `);
    }
    setPlusOpen(false);
    setDismissed(false);
    focusInput();
  };

  const pickLang = row => {
    setLangKey(row.key);
    setAudioKey('all'); // filtro catálogo: todos los resultados; el idioma manda el stream
    setLangOpen(false);
    setAudioOpen(false);
    onLangChange?.(row.key);
    focusInput();
  };

  const send = () => {
    if (!canSend || busy) return;
    latest.current.onSend?.(draft.trim(), { attachments, model, audio, lang, smart });
    setDraft('');
    setAttachments([]);
    setDismissed(false);
    closeMenus();
    focusInput();
  };

  const toggleListen = () => {
    if (listening) {
      dictation.current += 1;
      setListening(false);
      return;
    }
    const seq = ++dictation.current;
    setListening(true);
    Promise.resolve(latest.current.onDictate?.()).then(
      text => {
        if (seq !== dictation.current) return;
        setListening(false);
        if (text) setDraft(d => (d.trim() ? `${d.trimEnd()} ${text}` : text));
        focusInput();
      },
      () => {
        if (seq === dictation.current) setListening(false);
      }
    );
  };

  const onKeyDown = e => {
    if (open && list.length) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        setActive((cursor + (e.key === 'ArrowDown' ? 1 : list.length - 1)) % list.length);
        return;
      }
      if ((e.key === 'Enter' && !e.shiftKey) || e.key === 'Tab') {
        e.preventDefault();
        pick(list[cursor]);
        return;
      }
    }
    if (e.key === 'Escape') {
      if (open) {
        e.preventDefault();
        setDismissed(true);
        closeMenus();
      } else if (collapsed && revealed) {
        e.preventDefault();
        setRevealed(false);
      }
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const down = e => {
    if (e.button !== 0 || !armed) return;
    setPressed(true);
  };
  const up = () => setPressed(false);

  // La chispa sigue al cursor por encima de la barra, como el foco de ChromaGrid.
  const trackPointer = e => {
    const el = rootRef.current;
    if (!el) return;
    const box = el.getBoundingClientRect();
    el.style.setProperty('--pb-mx', `${(e.clientX - box.left).toFixed(1)}px`);
    el.style.setProperty('--pb-my', `${(e.clientY - box.top).toFixed(1)}px`);
  };

  return (
    <div
      ref={rootRef}
      className={`prompt-bar${className ? ` ${className}` : ''}`}
      data-busy={busy ? '' : undefined}
      data-max={maxed ? '' : undefined}
      data-collapsed={collapsed ? '' : undefined}
      data-drop={dropDown ? '' : undefined}
      data-tools={toolsOpen ? undefined : 'off'}
      data-smart={smart ? '' : undefined}
      onPointerMove={trackPointer}
      style={{
        '--pb-bg': background,
        '--pb-ink': color,
        '--pb-menu': menuBackground,
        '--pb-w': `${width}px`,
        '--pb-radius': `${radius}px`,
        '--pb-spark': sparkColor,
        '--pb-press': pressScale
      }}
    >
      {open ? (
        <div
          ref={menuRef}
          className="prompt-bar__menu"
          role="listbox"
          aria-label={
            open === 'at' ? 'Sources' : open === 'slash' ? 'Commands' : open === 'model' ? 'Models' : (t('player.langAudio') || 'Idiomas')
          }
          data-kind={open}
        >
          <span ref={glowRef} className="prompt-bar__glow" aria-hidden="true" />
          {list.map((row, i) => (
            <button
              key={row.key}
              ref={el => {
                rowRefs.current[i] = el;
              }}
              type="button"
              role="option"
              aria-selected={i === cursor}
              className="prompt-bar__row"
              onMouseDown={e => e.preventDefault()}
              onPointerEnter={() => {
                setActive(i);
                /* idiomas: un solo nivel */
              }}
              onClick={() => pick(row)}
            >
              {open === 'at' ? <span className="prompt-bar__row-icon">{renderIcon(row.icon, 15)}</span> : null}
              <span className="prompt-bar__row-name">{row.name}</span>
              {row.description ? <span className="prompt-bar__row-desc">{row.description}</span> : null}
              {open === 'model' || open === 'audio' ? (
                <>
                  <span className="prompt-bar__row-tag">{row.tag || row.short || ''}</span>
                  <span
                    className="prompt-bar__row-check"
                    data-on={row.key === (open === 'audio' ? langKey : model?.key) ? '' : undefined}
                  >
                    <HugeiconsIcon icon={Tick02Icon} size={13} strokeWidth={2.5} />
                  </span>
                </>
              ) : null}
            </button>
          ))}
          {list.length === 0 ? <div className="prompt-bar__empty">No matches for “{query}”</div> : null}

          {false && open === 'audio' && langOpen && langs.length ? (
            <div className="prompt-bar__menu prompt-bar__submenu" data-kind="lang" role="menu" aria-label={t('audio.dub')}>
              <p className="prompt-bar__submenu-label">{t('audio.dub')}</p>
              {langs.map(option => (
                <button
                  key={option.key}
                  type="button"
                  role="menuitemradio"
                  aria-checked={option.key === langKey}
                  className="prompt-bar__row prompt-bar__sub-row"
                  onMouseDown={e => e.preventDefault()}
                  onClick={() => pickLang(option)}
                >
                  <span className="prompt-bar__row-name">{option.name}</span>
                  <span className="prompt-bar__row-check" data-on={option.key === langKey ? '' : undefined}>
                    <HugeiconsIcon icon={Tick02Icon} size={13} strokeWidth={2.5} />
                  </span>
                </button>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      <div
        className="prompt-bar__field"
        role="presentation"
        data-max={maxed ? '' : undefined}
        onPointerDown={e => {
          if (e.target === e.currentTarget || e.target === inputRef.current) closeMenus();
        }}
        onClick={() => {
          setRevealed(true);
          focusInput();
        }}
      >
        <span className="prompt-bar__spot" aria-hidden="true" />
        {!lite && <canvas ref={sparkRef} className="prompt-bar__sparks" aria-hidden="true" />}
        {attachments.length > 0 ? (
          <div className="prompt-bar__chips">
            {attachments.map((file, i) => (
              <span key={`${file}-${i}`} className="prompt-bar__chip">
                <HugeiconsIcon icon={File02Icon} size={12} strokeWidth={2} />
                <span className="prompt-bar__chip-name">{file}</span>
                <button
                  type="button"
                  className="prompt-bar__chip-x"
                  aria-label={`Remove ${file}`}
                  onClick={() => setAttachments(a => a.filter((_, j) => j !== i))}
                >
                  <HugeiconsIcon icon={Cancel01Icon} size={10} strokeWidth={2.5} />
                </button>
              </span>
            ))}
          </div>
        ) : null}

        <textarea
          ref={inputRef}
          className="prompt-bar__input"
          rows={1}
          value={draft}
          placeholder={listening ? 'Listening…' : smart ? t('search.smartPlaceholder') : placeholder}
          aria-label="Prompt"
          onChange={e => {
            setDraft(e.target.value);
            typing.current.energy = Math.min(1.6, typing.current.energy + 0.22);
            typing.current.strokes = Math.min(4, typing.current.strokes + 1);
            setDismissed(false);
            closeMenus();
            setActive(0);
          }}
          onFocus={() => {
            if (programmatic.current) return;
            closeMenus();
          }}
          onKeyDown={onKeyDown}
        />

        <div className="prompt-bar__tools" data-open={toolsOpen ? 'true' : 'false'} aria-hidden={toolsOpen ? undefined : true}>
          <div className="prompt-bar__tools-inner">
            <div className="prompt-bar__bar">
              <button
                type="button"
                className="prompt-bar__tool"
                aria-label="Add files and sources"
                aria-expanded={plusOpen}
                data-tv-back=""
                data-on={plusOpen ? '' : undefined}
                style={sources.length ? undefined : { display: 'none' }}
                onMouseDown={e => e.preventDefault()}
                onClick={() => {
                  setModelOpen(false);
                  setAudioOpen(false);
                  setLangOpen(false);
                  setActive(0);
                  setPlusOpen(v => !v);
                  focusInput();
                }}
              >
                <HugeiconsIcon icon={PlusSignIcon} size={16} strokeWidth={2} />
              </button>
              {models.length > 0 ? (
                <button
                  type="button"
                  className="prompt-bar__pick"
                  aria-label="Choose model"
                  aria-expanded={modelOpen}
                  data-tv-back=""
                  data-on={modelOpen ? '' : undefined}
                  onMouseDown={e => e.preventDefault()}
                  onClick={() => {
                    setPlusOpen(false);
                    setAudioOpen(false);
                    setLangOpen(false);
                    setActive(Math.max(0, models.indexOf(model)));
                    setModelOpen(v => !v);
                    focusInput();
                  }}
                >
                  <span>{model.name}</span>
                  <HugeiconsIcon icon={ArrowDown01Icon} size={12} strokeWidth={2.4} />
                </button>
              ) : null}
              {audios.length > 0 ? (
                <button
                  type="button"
                  className="prompt-bar__pick"
                  aria-label={t('player.langAudio') || 'Idiomas'}
                  aria-expanded={langOpen || audioOpen}
                  data-tv-back=""
                  data-on={langOpen || audioOpen ? '' : undefined}
                  onMouseDown={e => e.preventDefault()}
                  onClick={() => {
                    setPlusOpen(false);
                    setModelOpen(false);
                    setAudioOpen(false);
                    setActive(Math.max(0, langs.findIndex(l => l.key === langKey)));
                    setLangOpen(v => !v);
                    focusInput();
                  }}
                >
                  <span>
                    {t('player.langAudio') || 'Idiomas'}
                    {lang ? ` · ${lang.short}` : ''}
                  </span>
                  <HugeiconsIcon icon={ArrowDown01Icon} size={12} strokeWidth={2.4} />
                </button>
              ) : null}
              <span className="prompt-bar__spacer" />
              {onSmartChange ? (
                <button
                  type="button"
                  className="prompt-bar__smart"
                  aria-label={t('search.smart')}
                  aria-pressed={smart}
                  title={t('search.smart')}
                  onMouseDown={e => e.preventDefault()}
                  onClick={() => {
                    closeMenus();
                    onSmartChange(!smart);
                    focusInput();
                  }}
                >
                  <SmartAvatar awake={smart} />
                  <span className="prompt-bar__smart-label">{t('search.smart')}</span>
                </button>
              ) : null}
              {onDictate ? (
                <button
                  type="button"
                  className="prompt-bar__tool"
                  aria-label={listening ? 'Stop dictation' : 'Dictate'}
                  aria-pressed={listening}
                  data-on={listening ? '' : undefined}
                  onMouseDown={e => e.preventDefault()}
                  onClick={toggleListen}
                >
                  {listening ? (
                    <span className="prompt-bar__eq" aria-hidden="true">
                      <i />
                      <i />
                      <i />
                    </span>
                  ) : (
                    <HugeiconsIcon icon={Mic01Icon} size={15} strokeWidth={2} />
                  )}
                </button>
              ) : null}
              <button
                type="button"
                className="prompt-bar__send"
                disabled={!armed}
                aria-label={busy ? 'Stop' : 'Send'}
                data-armed={armed ? '' : undefined}
                data-pressed={pressed ? '' : undefined}
                onMouseDown={e => e.preventDefault()}
                onPointerDown={down}
                onPointerUp={up}
                onPointerCancel={up}
                onPointerLeave={up}
                onClick={() => {
                  if (busy) latest.current.onStop?.();
                  else send();
                }}
              >
                <SendGlyph busy={busy} morphDuration={morphDuration} squash={squash} tilt={tilt} />
              </button>
            </div>
          </div>
        </div>
      </div>
      {onSmartChange ? <span className="prompt-bar__aura" aria-hidden="true"><i /><b /></span> : null}
    </div>
  );
}
