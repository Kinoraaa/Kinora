import { useEffect, useState } from 'react';
import { ArrowLeft, Play, Search, X } from 'lucide-react';
import { useI18n } from '../i18n';
import { isUpcoming } from '../lib/release';
import { pathFor } from '../lib/routes';
import { rememberSaga, sagaBlocks } from '../lib/sagaQueue';
import { SAGAS, filterSagaEntries, sagaCover, sagaEntries, sagaFilterOptions, sagaImage, sagaMatches, sagaPosters, visibleSagaTitles } from '../lib/sagas';
import { tmdbSize } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import { ResponsiveBanner } from './AdPanel';
import FilterSelect from './FilterSelect';
import { AdCover, Art } from './Showcase';
import './SagaView.css';

function SagaLink({ onNavigate, children, ...props }) {
  return (
    <a {...props} onClick={event => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      onNavigate();
    }}>
      {children}
    </a>
  );
}

function countLabel(saga, ids, t) {
  const entries = sagaEntries(saga, ids, 'en', 'chronological');
  const counts = [
    [entries.filter(item => item.format === 'movie').length, 'countMovie', 'countMovies'],
    [entries.filter(item => item.format === 'tv').length, 'countSeries', 'countSeriesPlural'],
    [entries.filter(item => item.format === 'short').length, 'countShort', 'countShorts'],
    [entries.filter(item => item.format === 'special').length, 'countSpecial', 'countSpecials']
  ];
  return counts.filter(([n]) => n).map(([n, single, plural]) => t(`sagas.${n === 1 ? single : plural}`, { n })).join(' · ');
}

/** Los pósters de la saga cortados en franjas con la inclinación de la K. */
function Slices({ saga, ids, n }) {
  const posters = sagaPosters(saga, ids, n);
  if (posters.length < 3) return null;
  return (
    <span className="saga-slices" aria-hidden="true">
      {posters.map(item => <i key={item.id}><Art src={item.poster} /></i>)}
    </span>
  );
}

function SagaTile({ card, lead, eager, start, onSaga, t }) {
  const { saga, ids, art } = card;
  return (
    <SagaLink
      className={`saga-tile${lead ? ' saga-tile--lead' : ''}`}
      href={pathFor({ name: 'sagas', slug: saga.slug })}
      data-tv-focus-key={`saga-${saga.slug}`}
      data-tv-start={start ? '' : undefined}
      onNavigate={() => onSaga(saga.slug)}
    >
      <Art src={sagaImage(art.backdrop || art.poster, lead ? 'w1280' : 'w780')} eager={eager} />
      {lead ? <Slices saga={saga} ids={ids} n={4} /> : null}
      <span className="saga-tile__copy">
        <strong>{t(`sagas.entries.${saga.slug}.name`)}</strong>
        <span>{countLabel(saga, ids, t)}</span>
      </span>
    </SagaLink>
  );
}

function SagaBlock({ shape, items, first, onSaga, t }) {
  const [adless, setAdless] = useState(false);
  const big = shape !== 'trio' && (shape !== 'rest' || items.length < 3);
  return (
    <div className={`saga-block saga-block--${shape}`} data-n={items.length} data-adless={adless ? '' : undefined}>
      {items.map((card, index) => (
        <SagaTile key={card.saga.slug} card={card} lead={big && index === 0} eager={first} start={first && index === 0} onSaga={onSaga} t={t} />
      ))}
      {shape === 'ad' && !adless
        ? <AdCover art={sagaImage(items[1].art.poster, 'w92')} label={t('ads.label')} onEmpty={() => setAdless(true)} />
        : null}
    </div>
  );
}

function Gallery({ cards, onSaga, t, missing }) {
  const [query, setQuery] = useState('');
  const searching = Boolean(query.trim());
  const found = cards.filter(({ saga, ids }) => sagaMatches(t(`sagas.entries.${saga.slug}.name`), ids, query));
  return (
    <main className="sagas showcase shell view">
      <header className="sagas__head">
        <div>
          <h1>{t('sagas.title')}</h1>
          <p>{t('sagas.intro')}</p>
        </div>
        <form className="sagas__search mv-glass" role="search" onSubmit={event => event.preventDefault()}>
          <Search size={19} aria-hidden="true" />
          <input
            type="search"
            value={query}
            onChange={event => setQuery(event.target.value)}
            placeholder={t('sagas.searchPlaceholder')}
            aria-label={t('sagas.searchLabel')}
            enterKeyHint="search"
            autoComplete="off"
          />
          {query && (
            <button type="button" onClick={() => setQuery('')} aria-label={t('sagas.searchClear')}>
              <X size={16} aria-hidden="true" />
            </button>
          )}
        </form>
      </header>
      {missing && <p className="sagas__notice" role="status">{t('sagas.missing')}</p>}
      {found.length ? (
        <div className="saga-wall">
          {sagaBlocks(found, !searching).map((block, index) => (
            <SagaBlock key={block.items[0].saga.slug} {...block} first={index === 0} onSaga={onSaga} t={t} />
          ))}
        </div>
      ) : <p className="sagas__notice">{t(searching ? 'sagas.noResults' : 'sagas.none')}</p>}
    </main>
  );
}

function Step({ item, number, lite, onTitle, t }) {
  const soon = isUpcoming(item.release);
  const facts = [item.year, t(`sagas.${item.format}`), item.note && t(`sagas.${item.note}`),
    item.provisional && t('sagas.provisional')].filter(Boolean);
  return (
    <li>
      <SagaLink
        className="saga-step"
        href={pathFor({ name: 'title', item }, t)}
        data-tv-focus-key={`paso-${item.id}`}
        onNavigate={() => onTitle(item)}
      >
        <span className="saga-step__art">
          <Art src={lite ? item.thumbnail : tmdbSize(item.backdrop, 'w780') || item.poster} />
          {soon ? <span className="saga-step__soon">{t('sagas.upcoming')}</span> : null}
        </span>
        <b dir="ltr">{number}</b>
        <span className="saga-step__copy">
          <strong>{item.title}</strong>
          <span>{facts.map(fact => <span key={fact}>{fact}</span>)}</span>
        </span>
      </SagaLink>
    </li>
  );
}

// Una docena llena filas de 1, 2, 3 y 4: el anuncio puede ir en medio sin dejar huecos.
const DOZEN = 12;

export default function SagaView({ route, parental, onSaga, onRouteChange, onTitle, onPlay }) {
  const { t, locale } = useI18n();
  const { lite } = useTvMode();
  const { slug, track: line, order: sort, filter: shown } = route;
  // El reproductor sigue la misma lista que se estaba viendo aquí.
  useEffect(() => {
    if (slug) rememberSaga({ slug, track: line, order: sort, filter: shown });
  }, [slug, line, sort, shown]);

  const cards = SAGAS.flatMap(saga => {
    const tracks = saga.tracks
      .map(track => ({ ...track, ids: visibleSagaTitles(track.ids, parental) }))
      .filter(track => track.ids.length);
    const ids = [...new Set(tracks.flatMap(track => track.ids))];
    return ids.length ? [{ saga, tracks, ids, art: sagaCover(saga, ids) }] : [];
  });
  const selected = cards.find(({ saga }) => saga.slug === route.slug);
  if (!selected) return <Gallery cards={cards} onSaga={onSaga} t={t} missing={Boolean(route.slug)} />;

  const { saga, tracks, ids, art } = selected;
  const order = route.order === 'chronological' ? 'chronological' : 'release';
  const chosen = tracks.find(track => track.key === route.track);
  const track = chosen || (order === 'chronological' || tracks.length === 1 ? tracks[0] : null);
  const entries = sagaEntries(saga, track?.ids || ids, locale, order);
  // "Mostrar" solo ofrece lo que existe en esta saga.
  const filterOptions = sagaFilterOptions(saga, entries);
  const filter = filterOptions.includes(route.filter) ? route.filter : 'all';
  const items = filterSagaEntries(saga, entries, filter);
  const first = items.find(item => item.note !== 'companion'
    && (item.format === 'movie' || !saga.teamMovies && item.format === 'tv') && !isUpcoming(item.release))
    || items.find(item => !isUpcoming(item.release));
  const split = items.length > DOZEN + 4;
  const parts = split ? [items.slice(0, DOZEN), items.slice(DOZEN)] : [items];

  return (
    <main className="sagas showcase shell view" data-saga={saga.slug}>
      <header className="saga-hero">
        <Art src={sagaImage(art.backdrop, 'w1280')} eager className="saga-hero__art" />
        <Slices saga={saga} ids={ids} n={5} />
        <div className="saga-hero__copy">
          <SagaLink className="saga-hero__back" href="/sagas" onNavigate={() => onSaga()}>
            <ArrowLeft size={17} aria-hidden="true" /> {t('sagas.all')}
          </SagaLink>
          <h1>{t(`sagas.entries.${saga.slug}.name`)}</h1>
          <span className="saga-hero__count">{countLabel(saga, ids, t)}</span>
          <p>{t(`sagas.entries.${saga.slug}.description`)}</p>
          {first && (
            <SagaLink className="btn btn--play" data-tv-start="" data-tv-focus-key="empezar-saga"
              href={pathFor({ name: 'title', item: first }, t)} onNavigate={() => onPlay(first)}>
              <Play size={17} fill="currentColor" aria-hidden="true" />
              {t('sagas.start')}
            </SagaLink>
          )}
        </div>
      </header>

      <section aria-labelledby="saga-order">
        <div className="sagas__toolbar">
          <h2 id="saga-order">{t('sagas.order')}</h2>
          <div className="sagas__filters">
            <div className="sagas__switch mv-glass" role="group" aria-label={t('sagas.order')}>
              {['release', 'chronological'].map(value => (
                <button
                  type="button"
                  key={value}
                  aria-pressed={order === value}
                  onClick={() => onRouteChange({
                    order: value,
                    track: value === 'chronological' && tracks.length > 1 && !chosen ? tracks[0].key : route.track
                  })}
                >
                  {t(`sagas.${value}`)}
                </button>
              ))}
            </div>
            {tracks.length > 1 ? (
              <FilterSelect
                className="sagas__select"
                label={t('sagas.track')}
                anyLabel={t('sagas.allTracks')}
                value={track?.key || ''}
                options={tracks.map(choice => ({ value: choice.key, label: t(`sagas.tracks.${choice.key}`) }))}
                onChange={value => onRouteChange({ track: value, order: value ? order : 'release' })}
              />
            ) : null}
            {filterOptions.length > 1 ? (
              <FilterSelect
                className="sagas__select"
                label={t('sagas.show')}
                anyLabel={t('sagas.filters.all')}
                value={filter === 'all' ? '' : filter}
                options={filterOptions.map(value => ({ value, label: t(`sagas.filters.${value}`) }))}
                onChange={value => onRouteChange({ filter: value || 'all' })}
              />
            ) : null}
          </div>
        </div>
        <p role="status" className="sagas__sr-only">
          {t('sagas.sorted', { order: t(`sagas.${order}`), n: items.length })}
        </p>
        {items.length ? parts.map((part, index) => (
          <div key={index}>
            <ol className="saga-steps" data-long={items.length > 9 ? '' : undefined} start={index * DOZEN + 1}>
              {part.map((item, at) => (
                <Step key={item.id} item={item} number={index * DOZEN + at + 1} lite={lite} onTitle={onTitle} t={t} />
              ))}
            </ol>
            <ResponsiveBanner className="sagas__ad" />
          </div>
        )) : <p className="sagas__notice">{t('sagas.emptyFilter')}</p>}
      </section>
    </main>
  );
}
