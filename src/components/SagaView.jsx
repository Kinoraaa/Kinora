import { useState } from 'react';
import { ArrowLeft, Play, Search, X } from 'lucide-react';
import { useI18n } from '../i18n';
import { isUpcoming } from '../lib/release';
import { pathFor } from '../lib/routes';
import { SAGAS, filterSagaEntries, sagaCover, sagaEntries, sagaFilterOptions, sagaImage, sagaMatches, visibleSagaTitles } from '../lib/sagas';
import { useTvMode } from '../lib/tvMode';
import { ResponsiveBanner } from './AdPanel';
import AnimatedList from './AnimatedList';
import { ChromaGrid } from './ChromaGrid';
import FilterSelect from './FilterSelect';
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

function SagaBanner({ art, children, ...props }) {
  return (
    <header {...props}>
      {art?.backdrop && <img className="sagas__backdrop" src={sagaImage(art.backdrop, 'w1280')} alt="" fetchPriority="high" />}
      <div className="sagas__banner-copy">{children}</div>
    </header>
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

// Portada de la galería: un muro inclinado con los pósters de todas las sagas
// (se repiten si el control parental deja pocas, para llenar el muro).
const WALL_SIZE = 30;
function PosterWall({ cards }) {
  const posters = cards.map(({ saga, art }) => ({ slug: saga.slug, src: sagaImage(art.poster, 'w185') })).filter(p => p.src);
  if (!posters.length) return null;
  const wall = Array.from({ length: WALL_SIZE }, (_, i) => posters[i % posters.length]);
  return (
    <div className="sagas__wall" aria-hidden="true">
      {wall.map((poster, i) => <img key={`${poster.slug}-${i}`} src={poster.src} alt="" loading={i < 10 ? 'eager' : 'lazy'} />)}
    </div>
  );
}

function Gallery({ cards, onSaga, t, missing }) {
  const [query, setQuery] = useState('');
  const items = cards.filter(({ saga, ids }) => sagaMatches(t(`sagas.entries.${saga.slug}.name`), ids, query)).map(({ saga, ids, art }) => ({
    id: saga.slug,
    url: pathFor({ name: 'sagas', slug: saga.slug }),
    title: t(`sagas.entries.${saga.slug}.name`),
    subtitle: countLabel(saga, ids, t),
    image: sagaImage(art.poster, 'w342'),
    alt: '',
    accent: saga.accent
  }));
  return (
    <main className="sagas shell view">
      <header className="sagas__banner sagas__banner--gallery">
        <PosterWall cards={cards} />
        <div className="sagas__banner-copy">
          <h1>{t('sagas.title')}</h1>
          <p>{t('sagas.intro')}</p>
          <form className="sagas__search" role="search" onSubmit={event => event.preventDefault()}>
            <Search size={18} aria-hidden="true" />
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
        </div>
      </header>
      {missing && <p className="sagas__notice" role="status">{t('sagas.missing')}</p>}
      {items.length ? (
        <ChromaGrid
          items={items}
          className="sagas__grid"
          theme="site"
          cardRadius={16}
          gap={8}
          grayscale={0}
          dim={0.04}
          adEvery={10}
          onNavigate={item => onSaga(item.id)}
        />
      ) : <p className="sagas__notice">{t(query.trim() ? 'sagas.noResults' : 'sagas.none')}</p>}
    </main>
  );
}

export default function SagaView({ route, parental, onSaga, onRouteChange, onTitle }) {
  const { t, locale } = useI18n();
  const { lite } = useTvMode();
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
  // Mismos controles en todas las sagas: "Mostrar" solo ofrece lo que existe.
  const filterOptions = sagaFilterOptions(saga, entries);
  const filter = filterOptions.includes(route.filter) ? route.filter : 'all';
  const items = filterSagaEntries(saga, entries, filter);
  const first = items.find(item => item.note !== 'companion'
    && (item.format === 'movie' || !saga.teamMovies && item.format === 'tv') && !isUpcoming(item.release))
    || items.find(item => !isUpcoming(item.release));
  const listItems = items.map((item, index) => ({
    id: item.id,
    media: item,
    href: pathFor({ name: 'title', item }, t),
    image: item.thumbnail,
    imageLoading: 'lazy',
    title: `${index + 1} · ${item.title}`,
    description: [t(`sagas.${item.format}`), item.year, item.note && t(`sagas.${item.note}`),
      item.provisional && t('sagas.provisional')].filter(Boolean).join(' · '),
    meta: isUpcoming(item.release) ? t('sagas.upcoming') : undefined
  }));
  const name = t(`sagas.entries.${saga.slug}.name`);

  return (
    <main className="sagas shell view" data-saga={saga.slug} style={{ '--saga-accent': saga.accent }}>
      <SagaLink className="sagas__back" href="/sagas" onNavigate={() => onSaga()}>
        <ArrowLeft size={17} aria-hidden="true" /> {t('sagas.all')}
      </SagaLink>
      <SagaBanner className="sagas__banner sagas__banner--detail" art={art}>
        {art?.poster && <img className="sagas__poster" src={sagaImage(art.poster, 'w342')} alt="" />}
        <div className="sagas__banner-text">
          <span className="sagas__eyebrow">{countLabel(saga, ids, t)}</span>
          <h1>{name}</h1>
          <p>{t(`sagas.entries.${saga.slug}.description`)}</p>
          {first && (
            <SagaLink className="sagas__start" href={pathFor({ name: 'title', item: first }, t)} onNavigate={() => onTitle(first)}>
              <Play size={16} fill="currentColor" aria-hidden="true" />
              {t('sagas.start')}
            </SagaLink>
          )}
        </div>
      </SagaBanner>

      <section className="sagas__timeline" aria-labelledby="saga-order">
        <div className="sagas__toolbar">
          <div className="sagas__toolbar-head">
            <h2 id="saga-order">{t('sagas.order')}</h2>
            <span className="sagas__count">{t('sagas.resultCount', { n: items.length })}</span>
          </div>
          <div className="sagas__filters">
            <div className="sagas__switch" role="group" aria-label={t('sagas.order')}>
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
            <FilterSelect
              className="sagas__select"
              label={t('sagas.track')}
              anyLabel={t(tracks.length > 1 ? 'sagas.allTracks' : 'sagas.singleTrack')}
              disabled={tracks.length < 2}
              value={tracks.length > 1 ? track?.key || '' : ''}
              options={tracks.length > 1 ? tracks.map(choice => ({ value: choice.key, label: t(`sagas.tracks.${choice.key}`) })) : []}
              onChange={value => onRouteChange({ track: value, order: value ? order : 'release' })}
            />
            <FilterSelect
              className="sagas__select"
              label={t('sagas.show')}
              anyLabel={t('sagas.filters.all')}
              disabled={!filterOptions.length}
              value={filter === 'all' ? '' : filter}
              options={filterOptions.map(value => ({ value, label: t(`sagas.filters.${value}`) }))}
              onChange={value => onRouteChange({ filter: value || 'all' })}
            />
          </div>
        </div>
        <p role="status" className="sagas__sr-only">
          {t('sagas.sorted', { order: t(`sagas.${order}`), n: items.length })}
        </p>
        {items.length ? (
          <AnimatedList
            items={listItems}
            onItemSelect={entry => onTitle(entry.media)}
            ariaLabel={t('sagas.order')}
            resetKey={[saga.slug, track?.key, order, filter].join(':')}
            selectOnHover={false}
            animation={lite ? 'none' : 'pop'}
            frame={false}
            width="100%"
            maxHeight={640}
            radius={12}
            gap={8}
            displayScrollbar={items.length > 6}
            className="sagas__episodes animated-list--episodes"
          />
        ) : <p className="sagas__notice">{t('sagas.emptyFilter')}</p>}
      </section>
      <ResponsiveBanner className="sagas__ad" />
    </main>
  );
}
