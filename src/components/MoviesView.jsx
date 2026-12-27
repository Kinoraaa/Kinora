import { useEffect, useState } from 'react';
import { ArrowRight, Check, Info, Play, Plus, Star } from 'lucide-react';
import BrowseView from './BrowseView';
import { Art, MosaicRail, Rail, Ticket, factsOf, genreNames } from './Showcase';
import { useI18n } from '../i18n';
import { api, mediaKey } from '../lib/media';
import { GENRE_SHAPES, TV_GENRE_SHAPES, dailyPicks, genreTiles, heroPicks, readable, resumeList, withArt } from '../lib/movieShowcase';
import { isRestrictedTitle } from '../lib/parental';
import { isUpcoming } from '../lib/release';
import { SAGAS, sagaCover, sagaEntries, sagaImage, visibleSagaTitles } from '../lib/sagas';
import { tmdbSize } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import './MoviesView.css';

const NO_FILTERS = { category: 'popular', genre: '', year: '', rating: '', sort: 'popularity', lang: '' };
const EMPTY = { trending: [], playing: [], classics: [], genres: [], loading: true };
const FRESH_MS = 10 * 60 * 1000;

// Al volver de una ficha la portada sale al instante y en la misma tira: en TV
// además es lo que permite devolver el foco a donde estaba.
const blank = () => ({ key: '', at: 0, data: null, strip: null });
const memories = { movie: blank(), tv: blank() };

/** Lo único que cambia entre Películas y Series. `texts` es su sección en los idiomas. */
const PAGES = {
  movie: {
    title: 'home.movies', texts: 'movies', shapes: GENRE_SHAPES, one: 'sagas.countMovie', many: 'sagas.countMovies', sagaMin: 3,
    decade: { key: 'ochenta', glyph: '80s', label: 'filters.year1980', year: '1980s' }
  },
  tv: {
    title: 'home.series', texts: 'shows', shapes: TV_GENRE_SHAPES, one: 'sagas.countSeries', many: 'sagas.countSeriesPlural', sagaMin: 2,
    // Documental, wéstern y reality no salen entre las más votadas: se piden aparte para su foto.
    rare: '99,37,10764',
    decade: { key: 'noventa', glyph: '90s', label: 'filters.year1990', year: '1990s' }
  }
};

const isShow = item => item.media === 'tv' || item.kind === 'tv';

function useShowcase(media, key, locale) {
  const memory = memories[media];
  const cached = memory.key === key && Date.now() - memory.at < FRESH_MS ? memory.data : null;
  const [state, setState] = useState(() => ({ key, data: cached || EMPTY }));

  useEffect(() => {
    if (memory.key === key && Date.now() - memory.at < FRESH_MS) {
      setState({ key, data: memory.data });
      return undefined;
    }
    const controller = new AbortController();
    const { signal } = controller;
    setState({ key, data: EMPTY });
    const list = params => api('/api/browse', { media, ...params }, signal).then(data => data.items ?? []);
    const genres = fetch(`/api/genres?media=${media}&lang=${encodeURIComponent(locale)}`, { signal })
      .then(res => (res.ok ? res.json() : {})).then(data => data.genres ?? []);
    // Una fila que falla no se lleva a las demás.
    Promise.allSettled([
      list({ category: 'trending' }),
      list({ category: 'now_playing' }),
      // Las más votadas de siempre: fondos que cualquiera reconoce para los géneros.
      list({ sort: 'votes', batch: 1 }),
      genres,
      PAGES[media].rare ? list({ sort: 'votes', genre: PAGES[media].rare, batch: 1 }) : []
    ]).then(results => {
      if (signal.aborted) return;
      const [trending, playing, classics, names, rare] = results.map(result => (result.status === 'fulfilled' ? result.value : []));
      const data = { trending, playing, classics: [...classics, ...rare], genres: names, loading: false };
      if (results.every(result => result.status === 'fulfilled')) Object.assign(memory, { key, at: Date.now(), data, strip: null });
      setState({ key, data });
    });
    return () => controller.abort();
  }, [media, memory, key, locale]);

  return state.key === key ? state.data : EMPTY;
}

function Strips({ memory, items, genres, t, lite, tvMode, isSaved, onOpen, onPlay, onToggleSaved }) {
  const [active, setActive] = useState(() => Math.max(0, items.findIndex(item => item.id === memory.strip)));
  const names = genreNames(genres);
  const choose = index => {
    memory.strip = items[index].id;
    setActive(index);
  };

  return (
    <div className="mv-strips">
      {items.map((item, index) => {
        const on = index === active;
        const upcoming = isUpcoming(item.date);
        const saved = isSaved(item);
        const facts = factsOf(item, names);
        return (
          <article key={item.id} className={`mv-strip${on ? ' is-active' : ''}`}>
            <button
              type="button"
              className="mv-strip__frame"
              aria-label={item.title}
              aria-expanded={on}
              data-tv-focus-key={`tira-${item.id}`}
              data-tv-start={on ? '' : undefined}
              // Con el control, pasar por una tira ya la abre; con OK se entra a la ficha.
              onFocus={tvMode ? () => choose(index) : undefined}
              // Los botones van sobre la propia tira y «abajo» se los saltaba.
              onKeyDown={tvMode ? event => {
                if (event.key !== 'ArrowDown' && event.keyCode !== 40) return;
                const button = event.currentTarget.parentNode.querySelector('.mv-strip__actions button');
                if (!button) return;
                event.preventDefault();
                button.focus({ preventScroll: true });
              } : undefined}
              onClick={() => (on ? onOpen(item) : choose(index))}
            >
              <span className="mv-strip__art">
                <Art className="mv-strip__poster" src={tmdbSize(item.poster, 'w342')} eager />
                {on ? <Art className="mv-strip__backdrop" src={lite ? tmdbSize(item.backdrop, 'w780') : item.backdrop} eager /> : null}
              </span>
              {on ? null : <span className="mv-strip__spine" aria-hidden="true">{item.title}</span>}
            </button>
            {on ? (
              <div className="mv-strip__copy">
                <span className="mv-strip__plate mv-glass" aria-hidden="true" />
                <h2>{item.title}</h2>
                <p className="mv-strip__facts">
                  {item.rating ? <span className="mv-star"><Star size={14} fill="currentColor" aria-hidden />{item.rating}</span> : null}
                  {facts.map(fact => <span key={fact}>{fact}</span>)}
                </p>
                {item.overview ? <p className="mv-strip__plot">{item.overview}</p> : null}
                <div className="mv-strip__actions">
                  {upcoming ? <span className="mv-soon">{t('sagas.upcoming')}</span> : (
                    <button type="button" className="btn btn--play" data-tv-focus-key={`ver-${item.id}`} onClick={() => onPlay(item)}>
                      <Play size={17} fill="currentColor" aria-hidden />{t('title.play')}
                    </button>
                  )}
                  <button type="button" className="mv-round mv-glass" title={t('watch.details')} aria-label={t('watch.details')}
                    data-tv-focus-key={`ficha-${item.id}`} onClick={() => onOpen(item)}>
                    <Info size={19} aria-hidden />
                  </button>
                  <button type="button" className="mv-round mv-glass" aria-pressed={saved} title={t(saved ? 'title.inList' : 'title.myList')}
                    aria-label={t('title.myList')} data-tv-focus-key={`lista-${item.id}`} onClick={() => onToggleSaved(item)}>
                    {saved ? <Check size={19} aria-hidden /> : <Plus size={19} aria-hidden />}
                  </button>
                </div>
              </div>
            ) : null}
          </article>
        );
      })}
    </div>
  );
}

function sagaTiles(media, t, locale, parental) {
  const { many, sagaMin } = PAGES[media];
  const cards = SAGAS.flatMap(saga => {
    const ids = visibleSagaTitles(saga.tracks.flatMap(track => track.ids), parental);
    const titles = sagaEntries(saga, ids, locale, 'release').filter(item => item.format === media);
    if (titles.length < sagaMin) return [];
    // La portada de la saga es de una película: en Series va la foto de una de sus series.
    const image = media === 'tv' ? titles.find(item => item.backdrop)?.backdrop : sagaImage(sagaCover(saga, ids)?.backdrop, 'w780');
    return image ? [{ slug: saga.slug, total: titles.length, image: tmdbSize(image, 'w780') }] : [];
  });
  return dailyPicks(cards, 4).map(card => ({
    ...card, name: t(`sagas.entries.${card.slug}.name`), count: t(many, { n: card.total })
  }));
}

function Lists({ media, t, locale, parental, saved, signedIn, onList, onSagas, onPick }) {
  const { texts, one, many, decade } = PAGES[media];
  const sagas = sagaTiles(media, t, locale, parental);
  const numbers = [
    { key: decade.key, glyph: decade.glyph, label: t(decade.label), filters: { year: decade.year } },
    { key: 'ocho', glyph: '8+', label: t('filters.catTopRated'), filters: { rating: '8' } },
    { key: 'espanol', glyph: 'ñ', label: t('filters.langEs'), filters: { lang: 'es' } }
  ];
  return (
    <section className="mv-section" id="listas" aria-labelledby="listas-titulo">
      <div className="mv-section__head"><h2 id="listas-titulo">{t('movies.lists')}</h2></div>
      <div className="mv-lists">
        <button type="button" className="mv-list mv-list--mine" data-tv-focus-key="mi-lista" onClick={onList}>
          <span className="mv-list__fan" aria-hidden="true">
            {saved.slice(0, 4).reverse().map(item => <Art key={mediaKey(item)} src={tmdbSize(item.poster, 'w342')} />)}
            {saved.length ? null : <i><Plus size={34} /></i>}
          </span>
          <span className="mv-list__copy">
            <strong>{t('title.myList')}</strong>
            <span>{saved.length ? t(saved.length === 1 ? one : many, { n: saved.length })
              : t(`${texts}.${signedIn ? 'listEmpty' : 'listGuest'}`)}</span>
          </span>
        </button>
        {sagas.map((saga, index) => (
          <button key={saga.slug} type="button" className={`mv-list mv-list--saga mv-list--s${index + 1}`}
            data-tv-focus-key={`saga-${saga.slug}`} onClick={() => onSagas(saga.slug, media === 'tv' ? 'tv' : undefined)}>
            <Art src={saga.image} />
            <span className="mv-list__copy"><strong>{saga.name}</strong><span>{saga.count}</span></span>
          </button>
        ))}
        {numbers.map((item, index) => (
          <button key={item.key} type="button" className={`mv-list mv-list--number mv-glass mv-list--n${index + 1}`}
            data-tv-focus-key={`lista-${item.key}`} onClick={() => onPick(item.filters)}>
            <b aria-hidden="true" dir="ltr">{item.glyph}</b>
            <span>{item.label}</span>
          </button>
        ))}
        <button type="button" className="mv-list mv-list--all mv-glass" data-tv-focus-key="todas-las-sagas" onClick={() => onSagas()}>
          <strong>{t('sagas.all')}</strong>
          <ArrowRight size={26} aria-hidden />
        </button>
      </div>
    </section>
  );
}

function Genres({ tiles, active, t, onPick }) {
  return (
    <section className="mv-section" id="generos" aria-labelledby="generos-titulo">
      <div className="mv-section__head"><h2 id="generos-titulo">{t('movies.genres')}</h2></div>
      <div className="mv-genres">
        {tiles.map(tile => (
          <button key={tile.id} type="button" className={`mv-genre mv-genre--${tile.shape}`} aria-pressed={active === String(tile.id)}
            data-tv-focus-key={`genero-${tile.id}`} onClick={() => onPick({ genre: String(tile.id) })}>
            <span className="mv-genre__art"><Art src={tmdbSize(tile.image, 'w780')} /></span>
            <span className="mv-genre__name">{tile.name}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

/** Portada de Películas y de Series (`media`). Debajo sigue el catálogo completo, con sus filtros. */
export default function MoviesView({
  media, items, filters, onFiltersChange, onOpen, onPlay, onResume, onList, onSagas, onLogin,
  isSaved, onToggleSaved, saved = [], continueItems = [], signedIn = false, parental = false, ...catalog
}) {
  const { t, locale } = useI18n();
  const { active: tvMode, lite } = useTvMode();
  const page = PAGES[media];
  const data = useShowcase(media, `${locale}|${parental}`, locale);
  const allowed = list => (parental ? list.filter(item => !isRestrictedTitle(null, item)) : list);
  const shelf = list => allowed(list).filter(item => readable(item, locale));

  const strips = heroPicks(shelf([...data.trending, ...data.playing]));
  const shown = new Set(strips.map(item => item.id));
  const playing = withArt(shelf(data.playing).filter(item => !shown.has(item.id)));
  const names = genreNames(data.genres);
  const genres = genreTiles(data.genres, allowed([...data.classics, ...data.playing]), parental, page.shapes);
  // De cada serie, solo el último episodio.
  const resume = allowed(resumeList(continueItems.filter(entry => entry.media === media)));

  const jump = id => {
    const calm = lite || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const target = document.getElementById(id);
    target?.scrollIntoView({ block: 'start', behavior: calm ? 'auto' : 'smooth' });
    // El foco acompaña: con el control se quedaba arriba y la siguiente flecha devolvía la página.
    target?.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
  };
  const pick = next => {
    onFiltersChange({ ...NO_FILTERS, ...next });
    jump('catalogo');
  };

  const sections = [
    resume.length && ['seguir', t('history.continue')],
    playing.length && ['cartelera', t(`${page.texts}.nowPlaying`)],
    ['listas', t('movies.lists')],
    genres.length && ['generos', t('movies.genres')],
    ['catalogo', t('movies.catalog')]
  ].filter(Boolean);

  const lead = (
    <div className="movies showcase shell">
      <header className="mv-head">
        <h1>{t(page.title)}</h1>
        <nav className="mv-jump mv-glass" aria-label={t(page.title)}>
          {sections.map(([id, label]) => (
            <button key={id} type="button" data-tv-focus-key={`ir-${id}`} onClick={() => jump(id)}>{label}</button>
          ))}
        </nav>
      </header>

      {strips.length ? (
        <Strips memory={memories[media]} items={strips} genres={data.genres} t={t} lite={lite} tvMode={tvMode} isSaved={isSaved}
          onOpen={onOpen} onPlay={onPlay} onToggleSaved={onToggleSaved} />
      ) : data.loading ? (
        <div className="mv-strips mv-strips--loading" aria-busy="true" aria-label={t('common.loading')}>
          {Array.from({ length: 6 }, (_, index) => <span key={index} className={`mv-strip${index ? '' : ' is-active'}`}><i className="mv-strip__frame" /></span>)}
        </div>
      ) : null}

      {resume.length ? (
        <Rail id="seguir" title={t('history.continue')} tvMode={tvMode} t={t}>
          {resume.map(entry => <Ticket key={entry.id} entry={entry} t={t} onResume={onResume} />)}
        </Rail>
      ) : signedIn ? null : (
        <button type="button" className="mv-guest mv-glass" data-tv-focus-key="seguir-entrar" onClick={onLogin}>
          <span><strong>{t('history.continue')}</strong>{t(`${page.texts}.resumeGuest`)}</span>
          <b>{t('auth.login')}</b>
        </button>
      )}

      {playing.length ? (
        <MosaicRail id="cartelera" title={t(`${page.texts}.nowPlaying`)} items={playing} names={names} tvMode={tvMode} t={t} onOpen={onOpen} />
      ) : null}

      <Lists media={media} t={t} locale={locale} parental={parental} saved={allowed(saved.filter(item => isShow(item) === (media === 'tv')))}
        signedIn={signedIn} onList={onList} onSagas={onSagas} onPick={pick} />

      {genres.length ? <Genres tiles={genres} active={filters?.genre} t={t} onPick={pick} /> : null}
    </div>
  );

  return (
    <BrowseView {...catalog} lead={lead} title={t('movies.catalog')} media={media} items={items}
      filters={filters} onFiltersChange={onFiltersChange} onOpen={onOpen} />
  );
}
