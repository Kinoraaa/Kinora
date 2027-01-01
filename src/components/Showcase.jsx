// Piezas de la portada de Películas que también usa la ficha (TitleView.jsx).
import { Fragment, useLayoutEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Play, Star } from 'lucide-react';
import { mosaic, resumeState } from '../lib/movieShowcase';
import { AD_CREATIVES } from '../lib/ads';
import { tmdbSize } from '../lib/tmdbImage';
import AdFrame from './AdFrame';
import './Showcase.css';

// Fotos ya vistas en esta visita: el navegador las tiene, así que salen de una vez.
const seen = new Set();

/** Foto que aparece con un fundido la primera vez; mientras tanto se ve lo que haya debajo. */
export function Art({ src, eager = false, className = '' }) {
  const known = seen.has(src);
  const [ready, setReady] = useState(known);
  if (!src) return null;
  const show = () => {
    seen.add(src);
    setReady(true);
  };
  return (
    <img
      ref={node => { if (node?.complete && node.naturalWidth) show(); }}
      className={`mv-art${className ? ` ${className}` : ''}${ready ? ' is-ready' : ''}`}
      src={src}
      alt=""
      loading={eager || known ? 'eager' : 'lazy'}
      decoding={known ? 'auto' : 'async'}
      draggable={false}
      onLoad={show}
    />
  );
}

export const genreNames = genres => new Map(genres.map(genre => [Number(genre.id), genre.name]));

/** Año y dos géneros: lo justo para decidir sin abrir la ficha. */
export const factsOf = (item, names) => [item.year, ...(item.genre_ids ?? []).slice(0, 2).map(id => names.get(id))].filter(Boolean);

/** Fila que se desplaza de lado. En TV sobran las flechas: manda el foco. */
export function Rail({ id, title, className = '', tvMode, t, action = null, children }) {
  const track = useRef(null);
  const [edge, setEdge] = useState({ start: true, end: true });
  const measure = () => {
    const node = track.current;
    if (!node) return;
    const at = Math.abs(node.scrollLeft);
    const next = { start: at < 8, end: at + node.clientWidth > node.scrollWidth - 8 };
    setEdge(current => (current.start === next.start && current.end === next.end ? current : next));
  };
  useLayoutEffect(() => {
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [children]);
  const slide = way => {
    const node = track.current;
    const rtl = getComputedStyle(node).direction === 'rtl' ? -1 : 1;
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    node.scrollBy({ left: way * rtl * node.clientWidth * 0.8, behavior: calm ? 'auto' : 'smooth' });
  };
  const arrows = !tvMode && !(edge.start && edge.end);
  return (
    <section className={`mv-section ${className}`} id={id} aria-labelledby={`${id}-titulo`}>
      <div className="mv-section__head">
        <h2 id={`${id}-titulo`}>{title}</h2>
        {action || arrows ? (
          <div className="mv-arrows">
            {action}
            {arrows ? (
              <>
                <button type="button" className="mv-round mv-glass" disabled={edge.start} aria-label={t('movies.back')} onClick={() => slide(-1)}>
                  <ChevronLeft size={20} aria-hidden />
                </button>
                <button type="button" className="mv-round mv-glass" disabled={edge.end} aria-label={t('movies.forward')} onClick={() => slide(1)}>
                  <ChevronRight size={20} aria-hidden />
                </button>
              </>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="mv-rail" ref={track} onScroll={measure}>{children}</div>
    </section>
  );
}

/** Entrada de cine con lo que falta por ver. */
export function Ticket({ entry, t, onResume }) {
  const { minutes, progress } = resumeState(entry);
  return (
    <button type="button" className="mv-ticket" data-tv-focus-key={`seguir-${entry.id}`} onClick={() => onResume(entry)}>
      <span className="mv-ticket__paper">
        <Art src={tmdbSize(entry.backdrop, 'w780') || tmdbSize(entry.poster, 'w500')} />
        <span className="mv-ticket__scene">
          <span className="mv-ticket__title">
            <span>{entry.title}</span>
            {entry.media === 'tv' ? <small>T{entry.season || 1} · E{entry.episode || 1}</small> : null}
          </span>
          <span className="mv-ticket__bar"><i style={{ width: `${Math.round(progress * 100)}%` }} /></span>
        </span>
        <span className="mv-ticket__stub mv-glass">
          <Play size={26} fill="currentColor" aria-hidden />
          <span>{Number(entry.currentTime) > 0 ? t('movies.left', { n: minutes }) : t('watch.next')}</span>
        </span>
      </span>
    </button>
  );
}

/** Una película en grande, apilada, en vertical o inclinada. `slot` distingue el foco si se repite en la página. */
export function Tile({ item, shape, names, onOpen, slot = 'cine' }) {
  const tall = shape === 'tall';
  // En las piezas bajas no cabe la sinopsis sin tapar la foto.
  const plot = shape === 'wide' || tall ? item.overview : '';
  return (
    <button type="button" className={`mv-tile mv-tile--${shape}`} data-tv-focus-key={`${slot}-${item.id}`} onClick={() => onOpen(item)}>
      <Art src={tall ? tmdbSize(item.poster, 'w500') : tmdbSize(item.backdrop, 'w780')} />
      <span className="mv-tile__copy">
        <strong>{item.title}</strong>
        <span className="mv-tile__facts">
          {item.rating ? <span className="mv-star"><Star size={13} fill="currentColor" aria-hidden />{item.rating}</span> : null}
          {factsOf(item, names).map(fact => <span key={fact}>{fact}</span>)}
        </span>
        {plot ? <span className="mv-tile__plot">{plot}</span> : null}
      </span>
    </button>
  );
}

/** Anuncio con el tamaño de una portada del mosaico. Si la red no entrega nada, la fila se cierra sin él. */
export function AdCover({ art, label, onEmpty }) {
  const [empty, setEmpty] = useState(false);
  if (empty) return null;
  return (
    <aside className="mv-block mv-block--tall mv-ad" aria-label={label}>
      <Art src={tmdbSize(art, 'w92')} className="mv-ad__art" />
      <span className="mv-ad__label">{label}</span>
      <AdFrame creative={AD_CREATIVES.poster} label={label} onStatus={status => {
        if (status !== 'empty') return;
        setEmpty(true);
        onEmpty?.();
      }} />
    </aside>
  );
}

/** Fila de piezas de distinto tamaño: grande, pareja apilada o póster. `ad` mete un anuncio como una portada más. */
export function MosaicRail({ id, title, items, names, tvMode, t, onOpen, ad = false }) {
  return (
    <Rail id={id} title={title} className="mv-section--mosaic" tvMode={tvMode} t={t}>
      {mosaic(items).map((block, index) => (
        <Fragment key={block.items[0].id}>
          {ad && index === 2 ? <AdCover art={block.items[0].poster} label={t('ads.label')} /> : null}
          <div className={`mv-block mv-block--${block.shape}`}>
            {block.items.map(item => <Tile key={item.id} item={item} shape={block.shape} names={names} onOpen={onOpen} slot={id} />)}
          </div>
        </Fragment>
      ))}
    </Rail>
  );
}

/** Fila de fotos con la inclinación de la K. */
export function SlantRail({ id, title, items, names, tvMode, t, onOpen }) {
  return (
    <Rail id={id} title={title} className="mv-section--slant" tvMode={tvMode} t={t}>
      {items.map(item => <Tile key={item.id} item={item} shape="slant" names={names} onOpen={onOpen} slot={id} />)}
    </Rail>
  );
}

/** Los diez primeros, cada uno con su puesto en grande detrás del póster. */
export function RankRail({ id, title, items, tvMode, t, onOpen }) {
  return (
    <Rail id={id} title={title} tvMode={tvMode} t={t}>
      {items.slice(0, 10).map((item, index) => (
        <button key={item.id} type="button" className="mv-rank" data-tv-focus-key={`${id}-${item.id}`} onClick={() => onOpen(item)}>
          <b aria-hidden="true" dir="ltr">{index + 1}</b>
          <span className="mv-rank__poster"><Art src={tmdbSize(item.poster, 'w342')} /></span>
          <span className="mv-rank__copy">
            <strong>{item.title}</strong>
            <span className="mv-tile__facts">
              {item.rating ? <span className="mv-star"><Star size={13} fill="currentColor" aria-hidden />{item.rating}</span> : null}
              {item.year ? <span>{item.year}</span> : null}
            </span>
          </span>
        </button>
      ))}
    </Rail>
  );
}

const BENTO = ['wide', 'pair', 'pair', 'tall', 'tall'];

/** Mosaico fijo de cinco piezas por bloque; los pares van en espejo. No se desplaza. */
export function Bento({ items, names, onOpen, slot, loading = false }) {
  if (loading) {
    return <div className="mv-bento" aria-busy="true"><div className="mv-bento__block">{BENTO.map((shape, index) => <span key={index} className={`mv-tile mv-tile--${shape} is-loading`} />)}</div></div>;
  }
  const blocks = Array.from({ length: Math.floor(items.length / BENTO.length) },
    (_, index) => items.slice(index * BENTO.length, (index + 1) * BENTO.length));
  return (
    <div className="mv-bento">
      {blocks.map(block => (
        <div key={block[0].id} className="mv-bento__block">
          {block.map((item, index) => <Tile key={item.id} item={item} shape={BENTO[index]} names={names} onOpen={onOpen} slot={slot} />)}
        </div>
      ))}
    </div>
  );
}
