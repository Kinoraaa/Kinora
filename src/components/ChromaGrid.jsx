'use client';

import { startTransition, useEffect, useLayoutEffect, useRef, useState } from 'react';
import AdFrame from './AdFrame';
import { AD_CREATIVES } from '../lib/ads';
import { mediaKey } from '../lib/media';
import { posterSources } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import './ChromaGrid.css';

const THEMES = {
  dark: {
    '--chroma-frame': 'rgba(38, 35, 46, 0.66)',
    '--chroma-frame-edge': 'rgba(255, 255, 255, 0.08)',
    '--chroma-frame-highlight': 'rgba(255, 255, 255, 0.07)',
    '--chroma-frame-shadow': '0 22px 44px -20px rgba(0, 0, 0, 0.8), 0 6px 16px -8px rgba(0, 0, 0, 0.5)',
    '--chroma-tile': 'linear-gradient(180deg, #3a3644 0%, #27242f 100%)',
    '--chroma-tile-edge': 'rgba(255, 255, 255, 0.07)',
    '--chroma-tile-highlight': 'rgba(255, 255, 255, 0.12)',
    '--chroma-tile-shadow': '0 4px 10px -4px rgba(0, 0, 0, 0.7)',
    '--chroma-media-edge': 'rgba(255, 255, 255, 0.06)',
    '--chroma-well': 'rgba(255, 255, 255, 0.08)',
    '--chroma-ink': '#f4f4f5',
    '--chroma-muted': 'rgba(244, 244, 245, 0.55)',
    '--chroma-hover': 'brightness(1.12)',
    '--chroma-press': 'brightness(0.85)',
    '--chroma-badge': 'rgba(20, 18, 26, 0.62)',
    '--chroma-badge-ink': 'rgba(244, 244, 245, 0.92)',
    '--chroma-badge-edge': 'rgba(255, 255, 255, 0.14)'
  },
  // Acabado de Kinora: cristal azul, el mismo de la ficha y el reproductor.
  site: {
    '--chroma-frame': 'rgba(16, 40, 108, 0.55)',
    '--chroma-frame-edge': 'rgba(140, 190, 255, 0.16)',
    '--chroma-frame-highlight': 'rgba(255, 255, 255, 0.07)',
    '--chroma-frame-shadow': '0 26px 50px -30px rgba(2, 8, 32, 0.9)',
    '--chroma-tile': 'linear-gradient(180deg, rgba(48, 92, 190, 0.5) 0%, rgba(12, 32, 92, 0.72) 100%)',
    '--chroma-tile-edge': 'rgba(140, 190, 255, 0.16)',
    '--chroma-tile-highlight': 'rgba(255, 255, 255, 0.08)',
    '--chroma-tile-shadow': '0 10px 24px -14px rgba(2, 8, 32, 0.8)',
    '--chroma-media-edge': 'rgba(200, 225, 255, 0.14)',
    '--chroma-well': 'rgba(120, 175, 255, 0.1)',
    '--chroma-ink': '#eaf2ff',
    '--chroma-muted': 'rgba(200, 222, 255, 0.62)',
    '--chroma-hover': 'brightness(1.1)',
    '--chroma-press': 'brightness(0.9)',
    '--chroma-badge': 'rgba(6, 22, 70, 0.66)',
    '--chroma-badge-ink': 'rgba(234, 242, 255, 0.92)',
    '--chroma-badge-edge': 'rgba(180, 215, 255, 0.26)'
  },
  light: {
    '--chroma-frame': 'rgba(240, 240, 243, 0.8)',
    '--chroma-frame-edge': 'rgba(24, 24, 27, 0.07)',
    '--chroma-frame-highlight': 'rgba(255, 255, 255, 0.95)',
    '--chroma-frame-shadow': '0 22px 44px -22px rgba(24, 24, 27, 0.3), 0 6px 16px -10px rgba(24, 24, 27, 0.16)',
    '--chroma-tile': 'linear-gradient(180deg, #ffffff 0%, #f6f6f8 100%)',
    '--chroma-tile-edge': 'rgba(24, 24, 27, 0.08)',
    '--chroma-tile-highlight': 'rgba(255, 255, 255, 1)',
    '--chroma-tile-shadow': '0 4px 10px -5px rgba(24, 24, 27, 0.25)',
    '--chroma-media-edge': 'rgba(24, 24, 27, 0.06)',
    '--chroma-well': 'rgba(24, 24, 27, 0.05)',
    '--chroma-ink': '#27272a',
    '--chroma-muted': 'rgba(39, 39, 42, 0.55)',
    '--chroma-hover': 'brightness(0.97)',
    '--chroma-press': 'brightness(0.92)',
    '--chroma-badge': 'rgba(255, 255, 255, 0.76)',
    '--chroma-badge-ink': 'rgba(24, 24, 27, 0.86)',
    '--chroma-badge-edge': 'rgba(24, 24, 27, 0.1)'
  }
};

const DEFAULT_ITEMS = [
  {
    image: 'https://images.unsplash.com/photo-1514519334989-3d5c8b1a9f91?w=800&q=80&auto=format&fit=crop',
    title: 'Golden Hour',
    subtitle: 'Sky study',
    accent: '#ff8a4c'
  },
  {
    image: 'https://images.unsplash.com/photo-1520930528075-4ea5ead759f5?w=800&q=80&auto=format&fit=crop',
    title: 'Steel Arches',
    subtitle: 'Sculpture',
    accent: '#ff5a36'
  },
  {
    image: 'https://images.unsplash.com/photo-1511300636408-a63a89df3482?w=800&q=80&auto=format&fit=crop',
    title: 'Black Beach',
    subtitle: 'Landscape',
    accent: '#a98bff'
  },
  {
    image: 'https://images.unsplash.com/photo-1524400968894-6e997a66e03f?w=800&q=80&auto=format&fit=crop',
    title: 'Cloud Front',
    subtitle: 'Weather',
    accent: '#ffb27a'
  },
  {
    image: 'https://images.unsplash.com/photo-1778849097774-0ab2a873a858?w=800&q=80&auto=format&fit=crop',
    title: 'Pink Drift',
    subtitle: 'Sky study',
    accent: '#ff7eb6'
  },
  {
    image: 'https://images.unsplash.com/photo-1501630834273-4b5604d2ee31?w=800&q=80&auto=format&fit=crop',
    title: 'Cumulus',
    subtitle: 'Weather',
    accent: '#7cc4ff'
  }
];

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

const falloffStops = softness => {
  const core = clamp(1 - softness, 0, 0.95);
  const stops = [];
  for (let i = 0; i <= 12; i++) {
    const t = i / 12;
    const u = clamp((t - core) / Math.max(0.0001, 1 - core), 0, 1);
    const alpha = 1 - u * u * u * (u * (u * 6 - 15) + 10);
    stops.push(`rgba(0, 0, 0, ${alpha.toFixed(3)}) ${(t * 100).toFixed(1)}%`);
  }
  return stops.join(', ');
};

const AD_MIN_ITEMS = 4;

/**
 * Ficha de publicidad del grid. Si la red no entrega creatividad la ficha no
 * se pinta: antes quedaba un hueco con el marco y el texto, que era justo el
 * fallo de "a veces sale vacía".
 */
function AdCard() {
  const [empty, setEmpty] = useState(false);
  if (empty) return null;
  return (
    <article
      className="chroma-card chroma-card--ad"
      data-chroma-area=""
      data-ad="true"
      aria-label="Publicidad"
    >
      <span className="chroma-ad-badge">Publicidad</span>
      <div className="chroma-ad-host">
        <AdFrame
          creative={AD_CREATIVES.poster}
          onStatus={status => {
            if (status === 'empty') setEmpty(true);
          }}
        />
      </div>
      <span className="chroma-ad-caption">Anuncio · No es un título de Kinora</span>
    </article>
  );
}

export const ChromaGrid = ({
  items,
  columns = 3,
  minCardWidth = 180,
  gap = 12,
  radius = 260,
  softness = 0.6,
  damping = 0.45,
  fadeOut = 0.6,
  grayscale = 1,
  dim = 0.12,
  glow = 0.5,
  borderGlow = 1,
  reveal = 'spotlight',
  aspectRatio = '2 / 3',
  cardRadius = 22,
  showInfo = true,
  frame = false,
  theme = 'dark',
  onSelect,
  onNavigate,
  className = '',
  /** Inserta 1 ficha de publicidad cada N títulos (0 = off). */
  adEvery = 10,
}) => {
  const { active: tvMode, lite } = useTvMode();
  // Las capas de color de cada ficha (y su segunda copia del póster) nacen cuando el
  // puntero entra por primera vez: en un celular casi nunca llegan a hacer falta.
  const [lit, setLit] = useState(reveal === 'card');
  const rootRef = useRef(null);
  const settingsRef = useRef(null);
  const placeRef = useRef(null);
  const base = items?.length ? items : DEFAULT_ITEMS;
  const data = (() => {
    if (!adEvery || adEvery < 1) return base;
    const out = [];
    let mediaCount = 0;
    for (const item of base) {
      out.push(item);
      mediaCount += 1;
      if (mediaCount % adEvery === 0) {
        out.push({ __ad: true, id: `ad-${mediaCount}`, title: 'Publicidad' });
      }
    }
    // Filas cortas (menos de `adEvery` títulos): una ficha de anuncio al final.
    if (items?.length >= AD_MIN_ITEMS && mediaCount < adEvery) {
      out.push({ __ad: true, id: 'ad-end', title: 'Publicidad' });
    }
    return out;
  })();
  settingsRef.current = { damping, fadeOut, spotlight: reveal !== 'card', radius: Math.max(20, radius) };

  useEffect(() => {
    const root = rootRef.current;
    if (lite || !root) return undefined;
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    const state = { x: 0, y: 0, tx: 0, ty: 0, power: 0, target: 0, primed: false };
    let raf = 0;
    let last = 0;

    // El foco solo existe mientras el puntero está encima. Las posiciones se miden
    // al entrar (antes, en cada render) y solo las fichas que el foco toca
    // (`data-near`) pintan sus capas de color: fuera de él son invisibles.
    let live = false;
    let cards = [];
    const place = () => {
      if (!live) return;
      const box = root.getBoundingClientRect();
      const areas = [...root.querySelectorAll('[data-chroma-area]')].map(node => [node, node.getBoundingClientRect()]);
      cards = [];
      areas.forEach(([node, rect]) => {
        const left = rect.left - box.left;
        const top = rect.top - box.top;
        node.style.setProperty('--chroma-ox', `${left}px`);
        node.style.setProperty('--chroma-oy', `${top}px`);
        if (node.classList.contains('chroma-card')) {
          cards.push({ node, left, top, right: left + rect.width, bottom: top + rect.height });
        }
      });
      light();
    };
    const light = () => {
      const { radius: reach } = settingsRef.current;
      cards.forEach(({ node, left, top, right, bottom }) => {
        const dx = Math.max(left - state.x, 0, state.x - right);
        const dy = Math.max(top - state.y, 0, state.y - bottom);
        const near = live && dx * dx + dy * dy < reach * reach;
        if (near !== node.hasAttribute('data-near')) node.toggleAttribute('data-near', near);
      });
    };
    placeRef.current = place;

    const frame = now => {
      raf = 0;
      const s = settingsRef.current;
      if (!s) return;
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 1 / 60;
      last = now;
      const follow = reduce ? 1 : 1 - Math.exp(-dt / Math.max(0.01, s.damping * 0.32));
      state.x += (state.tx - state.x) * follow;
      state.y += (state.ty - state.y) * follow;
      const span = state.target > state.power ? 0.1 : Math.max(0.02, s.fadeOut * 0.35);
      state.power += (state.target - state.power) * (reduce ? 1 : 1 - Math.exp(-dt / span));
      root.style.setProperty('--chroma-x', `${state.x.toFixed(2)}px`);
      root.style.setProperty('--chroma-y', `${state.y.toFixed(2)}px`);
      root.style.setProperty('--chroma-power', state.power.toFixed(4));
      light();
      const settled =
        Math.abs(state.tx - state.x) < 0.1 &&
        Math.abs(state.ty - state.y) < 0.1 &&
        Math.abs(state.target - state.power) < 0.002;
      if (settled) {
        state.power = state.target;
        root.style.setProperty('--chroma-power', state.power.toFixed(4));
        last = 0;
        if (!state.target) {
          live = false;
          light();
        }
      } else {
        raf = requestAnimationFrame(frame);
      }
    };

    const wake = () => {
      if (!raf) raf = requestAnimationFrame(frame);
    };

    const onMove = event => {
      if (!settingsRef.current?.spotlight) return;
      const box = root.getBoundingClientRect();
      state.tx = event.clientX - box.left;
      state.ty = event.clientY - box.top;
      if (!state.primed || state.power < 0.02) {
        state.x = state.tx;
        state.y = state.ty;
        state.primed = true;
      }
      if (!live) {
        live = true;
        startTransition(() => setLit(true));
        place();
      }
      state.target = 1;
      wake();
    };

    const onLeave = () => {
      state.target = 0;
      wake();
    };

    const resizeObserver = new ResizeObserver(place);
    resizeObserver.observe(root);
    root.addEventListener('pointermove', onMove);
    root.addEventListener('pointerdown', onMove);
    root.addEventListener('pointerleave', onLeave);
    root.addEventListener('pointercancel', onLeave);

    return () => {
      cancelAnimationFrame(raf);
      resizeObserver.disconnect();
      live = false;
      light();
      root.style.removeProperty('--chroma-power');
      root.removeEventListener('pointermove', onMove);
      root.removeEventListener('pointerdown', onMove);
      root.removeEventListener('pointerleave', onLeave);
      root.removeEventListener('pointercancel', onLeave);
      placeRef.current = null;
    };
  }, [lite]);

  useLayoutEffect(() => {
    placeRef.current?.();
  });

  const glows = lit && !lite;
  const rootStyle = {
    ...(THEMES[theme] ?? THEMES.dark),
    '--chroma-cols': Math.max(1, Math.round(columns)),
    '--chroma-min': `${Math.max(80, minCardWidth)}px`,
    '--chroma-gap': `${Math.max(0, gap)}px`,
    '--chroma-r': `${Math.max(20, radius)}px`,
    '--chroma-stops': falloffStops(clamp(softness, 0, 1)),
    '--chroma-gray': clamp(grayscale, 0, 1),
    '--chroma-dim': clamp(dim, 0, 0.9),
    '--chroma-glow': clamp(glow, 0, 1),
    '--chroma-border': clamp(borderGlow, 0, 1),
    '--chroma-fade': `${Math.max(0, fadeOut)}s`,
    '--chroma-ratio': aspectRatio,
    '--chroma-radius': `${Math.max(0, cardRadius)}px`
  };

  return (
    <div
      ref={rootRef}
      className={`chroma-grid${frame ? ' has-frame' : ''}${className ? ` ${className}` : ''}`}
      data-reveal={reveal === 'card' ? 'card' : 'spotlight'}
      data-gray={grayscale > 0 ? '' : undefined}
      style={rootStyle}
    >
      <div className="chroma-grid-inner">
        {data.map((item, index) => {
          if (item?.__ad) return <AdCard key={`ad-${index}`} />;
          const accent = item.accent ?? item.borderColor ?? '#ffffff';
          const key = `${item.title}-${index}`;
          const entry = item.__entry;
          const focusId = `card-${mediaKey(item)}${entry?.episode ? `-${entry.season}-${entry.episode}` : ''}`;
          const art = posterSources(item.image, lite ? (tvMode ? 'w342' : 'w185') : '');
          const cardStyle = { '--chroma-accent': accent };
          const body = (
            <>
              {glows && <span className="chroma-wash" aria-hidden="true" />}
              <div className="chroma-media" data-chroma-area="">
                <img className="chroma-mono" {...art} alt={item.alt ?? item.title ?? ''} loading="lazy" decoding="async" />
                {!lite && !(grayscale > 0) && <span className="chroma-shade" aria-hidden="true" />}
                {glows && <img className="chroma-color" {...art} alt="" aria-hidden="true" loading="lazy" />}
                <span className="chroma-media-rim" aria-hidden="true" />
                {item.badge ? <span className="chroma-badge">{item.badge}</span> : null}
              </div>
              {showInfo && (item.title || item.subtitle) && (
                <div className="chroma-info">
                  {item.title && <span className="chroma-title">{item.title}</span>}
                  {item.subtitle && <span className="chroma-subtitle">{item.subtitle}</span>}
                </div>
              )}
              <span className="chroma-card-rim" aria-hidden="true" />
              {glows && <span className="chroma-card-glow" aria-hidden="true" />}
            </>
          );
          if (typeof onSelect === 'function') {
            return (
              <button
                key={key}
                type="button"
                className="chroma-card"
                data-chroma-area=""
                data-tv-focus-key={focusId}
                style={cardStyle}
                onClick={() => onSelect(item)}
              >
                {body}
              </button>
            );
          }
          return item.url ? (
            <a
              key={key}
              className="chroma-card"
              data-chroma-area=""
              data-tv-focus-key={focusId}
              style={cardStyle}
              href={item.url}
              target={onNavigate ? undefined : '_blank'}
              rel={onNavigate ? undefined : 'noopener noreferrer'}
              onClick={onNavigate ? event => {
                if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                event.preventDefault();
                onNavigate(item);
              } : undefined}
            >
              {body}
            </a>
          ) : (
            <article key={key} className="chroma-card" data-chroma-area="" style={cardStyle}>
              {body}
            </article>
          );
        })}
      </div>
      {frame && <span className="chroma-frame-rim" aria-hidden="true" />}
    </div>
  );
};

export default ChromaGrid;
