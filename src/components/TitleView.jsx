import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Bookmark, CalendarDays, Check, ChevronDown, Heart, Loader2, Lock, Play, Users } from 'lucide-react';
import { useAuth } from '../lib/auth';
import { isFavorite, toggleFavorite, useMyProfile } from '../lib/profile';
import PeekRating from './PeekRating';
import MediaRow from './MediaRow';
import ShareMenu from './ShareMenu';
import AdPanel, { ResponsiveBanner } from './AdPanel';
import { Art, Bento, MosaicRail, Rail, RankRail, SlantRail, Ticket, Tile, genreNames } from './Showcase';
import { AD_CREATIVES, useMediaQuery } from '../lib/ads';

import { useI18n, useT } from '../i18n';
import { pathFor } from '../lib/routes';
import { isUpcoming } from '../lib/release';
import { mediaKey, prefetchMovie } from '../lib/media';
import { readable, resumeList, withArt } from '../lib/movieShowcase';
import { firstRow, seasonSpans } from '../lib/titleLayout';
import { tmdbSize } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import './TitleView.css';

const RATING_LEVELS = new Map([
  ['G', 'general'], ['TV-Y', 'general'], ['TV-G', 'general'],
  ['PG', 'parental'], ['TV-PG', 'parental'],
  ['PG-13', 'teen'], ['TV-14', 'teen'],
  ['R', 'adult'], ['TV-MA', 'adult'], ['NC-17', 'adult']
]);

function useScrollEdges() {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    const update = () => {
      node.style.setProperty('--fade-top', node.scrollTop > 2 ? '12px' : '0px');
      node.style.setProperty('--fade-bottom', node.scrollHeight - node.clientHeight - node.scrollTop > 2 ? '22px' : '0px');
    };
    const observer = new ResizeObserver(update);
    observer.observe(node);
    for (const child of node.children) observer.observe(child);
    node.addEventListener('scroll', update, { passive: true });
    update();
    return () => { observer.disconnect(); node.removeEventListener('scroll', update); };
  });
  return ref;
}

/** Ancho disponible, de 8 en 8 px: el reparto de la fila no cambia por menos. */
function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const node = ref.current;
    const measure = () => setWidth(Math.floor(node.clientWidth / 8) * 8);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

const runtimeOf = (detail, t) => {
  if (detail?.runtime) return `${detail.runtime} min`;
  const seasons = detail?.seasons?.length ?? 0;
  if (seasons) return seasons === 1 ? t('title.seasonCountOne') : t('title.seasonCount', { n: seasons });
  return '';
};

function FavoriteButton({ item, detail }) {
  const t = useT();
  const { user } = useAuth();
  const profile = useMyProfile(user?.id);
  if (!user || !item?.id) return null;
  const entry = {
    id: item.id,
    media: (item.media ?? detail?.kind) === 'tv' ? 'tv' : 'movie',
    title: detail?.title || item.title || item.name || '',
    poster: detail?.poster || item.poster || ''
  };
  const on = isFavorite(profile, entry);
  return (
    <button
      type="button"
      className="btn btn--ghost"
      aria-pressed={on}
      onClick={() => toggleFavorite(entry).catch(() => {})}
      title={on ? t('profile.unfavorite') : t('profile.favorite')}
    >
      <Heart size={15} fill={on ? 'currentColor' : 'none'} />
      {on ? t('profile.favorited') : t('profile.favorite')}
    </button>
  );
}

// Los nombres de los géneros no cambian mientras la página está abierta.
const genreCache = new Map();

function useGenreNames(media, locale) {
  const key = `${media}|${locale}`;
  const [names, setNames] = useState(() => genreCache.get(key) ?? new Map());
  useEffect(() => {
    if (genreCache.has(key)) {
      setNames(genreCache.get(key));
      return undefined;
    }
    const controller = new AbortController();
    fetch(`/api/genres?media=${media}&lang=${encodeURIComponent(locale)}`, { signal: controller.signal })
      .then(res => (res.ok ? res.json() : {}))
      .then(data => {
        if (!data.genres?.length) return;
        genreCache.set(key, genreNames(data.genres));
        setNames(genreCache.get(key));
      })
      .catch(() => {});
    return () => controller.abort();
  }, [key, media, locale]);
  return names;
}

/** Banner a su medida y una película en lo que sobra de la fila. Sin anuncio no queda ninguno de los dos. */
function Billboard({ item, names, t, onOpen, slot = 'cartel' }) {
  const [empty, setEmpty] = useState(false);
  if (empty) return null;
  return (
    <div className="titleview__billboard">
      <AdPanel creative={AD_CREATIVES.leaderboard} label={t('ads.label')} onEmpty={() => setEmpty(true)} />
      {item ? <Tile item={item} shape="bill" names={names} onOpen={onOpen} slot={slot} /> : null}
    </div>
  );
}

/** Cada estante tiene su propia forma; los que no, usan las fichas de siempre. */
function Shelf({ row, names, t, locale, tvMode, onOpen }) {
  const id = `estante-${row.key || row.title}`;
  const items = row.items || [];
  const pieces = withArt(items).filter(item => readable(item, locale));
  const common = { id, title: row.title, tvMode, t, onOpen };
  if (row.key === 'top10') return <RankRail {...common} items={items} />;
  if (row.key === 'new' && pieces.length > 5) return <MosaicRail {...common} items={pieces} names={names} ad />;
  if (row.key === 'comedy' && pieces.length > 5) return <SlantRail {...common} items={pieces} names={names} />;
  return <MediaRow id={id} title={row.title} items={items} onOpen={onOpen} limit={20} adEvery={10} />;
}

export default function TitleView({
  item,
  detail,
  loading = false,
  error = '',
  related = [],
  relatedLoading = false,
  shelves = [],
  shelvesLoading = false,
  saved = false,
  restricted = false,
  audioLang,
  continueItems = [],
  onToggleSaved,
  onPlay,
  onResume,
  onOpen,
  onRetry,
  onRoom
}) {
  const { t, locale } = useI18n();
  const { active: tvMode, lite } = useTvMode();
  const synopsisRef = useScrollEdges();
  const seasonsRef = useScrollEdges();
  const isSeries = (item?.media ?? detail?.kind) === 'tv';
  const title = detail?.title || item?.title || '';
  const releaseDate = detail?.public_release_date
    ? new Date(`${detail.public_release_date}T00:00:00`)
    : null;
  const upcoming = isUpcoming(detail?.public_release_date);
  const { user } = useAuth();
  const userId = user?.id;
  const movieId = detail?.id;
  const imdbId = detail?.imdb_id || item?.imdb_id;
  useEffect(() => {
    if (!userId || !movieId || loading || error || isSeries || upcoming || restricted) return undefined;
    const connection = navigator.connection;
    if (connection?.saveData || ['slow-2g', '2g'].includes(connection?.effectiveType)) return undefined;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      if (document.visibilityState !== 'visible') return;
      prefetchMovie({ id: movieId, media: 'movie', lang: audioLang, imdb: imdbId }, controller.signal).catch(() => {});
    }, 1600);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [userId, movieId, imdbId, audioLang, loading, error, isSeries, upcoming, restricted]);
  const image = detail?.backdrop || item?.backdrop || detail?.poster || item?.poster;
  const backdrop = lite ? tmdbSize(image, 'w780') : image;
  const poster = detail?.poster || item?.poster;
  const rating = Number(detail?.rating ?? item?.rating ?? 0);
  const genres = detail?.genres ?? [];
  const descriptors = detail?.content_descriptors ?? [];
  const localRating = detail?.certification;
  const usRating = detail?.us_certification;
  const useUsRating = !RATING_LEVELS.has(localRating) && RATING_LEVELS.has(usRating);
  const certification = useUsRating ? usRating : localRating;
  const advisory = RATING_LEVELS.get(certification);
  const seasons = detail?.seasons ?? [];
  const overview = detail?.overview || item?.overview || '';
  const kindText = item?.kind === 'tv' ? t('home.series') : item?.kind === 'anime' ? 'Anime' : t('home.movies');
  const meta = [detail?.year || item?.year, kindText, runtimeOf(detail, t)].filter(Boolean);
  const votes = detail?.votes ?? item?.votes;
  const names = useGenreNames(isSeries ? 'tv' : 'movie', locale);
  const medium = useMediaQuery('(min-width: 1100px)');
  const [allRelated, setAllRelated] = useState(false);
  const near = withArt(related).filter(entry => readable(entry, locale));
  const waiting = relatedLoading && !related.length;
  const [rowRef, rowWidth] = useWidth();
  const [adGone, setAdGone] = useState(false);
  // Hasta saber qué hay que mostrar no se pide el anuncio: su formato depende de eso.
  const settled = rowWidth > 0 && (!loading || Boolean(isSeries ? detail : overview));
  const row = firstRow({
    width: rowWidth || 1200,
    text: settled ? overview || t('title.emptyOverview') : 'x'.repeat(500),
    seasons: seasons.length,
    related: waiting || near.length > 1,
    ad: !adGone
  });
  const spans = seasonSpans(seasons.length, row.cols || 1);
  const seasonRows = Math.ceil(seasons.length / (row.cols || 1));
  const covers = row.mode !== 'stack' && seasonRows === 1;
  // Las que suben a la primera fila no se repiten en el mosaico.
  const picks = near.slice(0, row.picks.length);
  const mosaicItems = near.slice(row.picks.length);
  const firstBlocks = medium ? 10 : 5;
  const resume = resumeList(continueItems, item);
  const gems = withArt(shelves.find(row => row.key === 'gems')?.items);
  const shareUrl =
    typeof window === 'undefined' || !item
      ? ''
      : `${window.location.origin}${pathFor({ name: 'title', item }, t)}`;

  const synopsis = (
    <section
      className="titleview__block titleview__block--synopsis"
      style={row.mode === 'side' && row.picks.length ? { flex: `0 0 ${row.synopsis}px` } : undefined}
    >
      <h2>{t('title.synopsis')}</h2>
      {loading && !overview ? (
        <div className="titleview__lines" aria-busy="true">
          <span />
          <span />
          <span />
        </div>
      ) : (
        <p ref={synopsisRef} tabIndex={0} aria-label={t('title.synopsis')}>{overview || t('title.emptyOverview')}</p>
      )}
    </section>
  );

  return (
    <main className="titleview showcase view">
      <div className="titleview__hero">
        {backdrop ? <div className="titleview__bg" style={{ backgroundImage: `url(${backdrop})` }} aria-hidden="true" /> : null}
        <div className="titleview__veil" aria-hidden="true" />

        <div className="shell titleview__inner">
          <div className="titleview__head">
            <div className="titleview__poster">
              {poster ? <img src={poster} alt={title} /> : <span>{title.slice(0, 2)}</span>}
            </div>

            <div className="titleview__lead">
              <span className="eyebrow">
                {kindText}
                {isSeries && seasons.length ? ` · ${seasons.length === 1 ? t('title.seasonCountOne') : t('title.seasonCount', { n: seasons.length })}` : ''}
              </span>
              <h1 className="titleview__title">{title}</h1>

              <div className="titleview__meta">
                <span>{meta.join(' · ')}</span>
                {rating > 0 ? (
                  <span className="titleview__score">
                    <PeekRating
                      value={rating / 2}
                      count={5}
                      shape="star"
                      readOnly
                      size={17}
                      riseDuration={0}
                      activeColor="#f5b400"
                      idleColor="rgba(234, 242, 255, 0.22)"
                    />
                    <strong>{rating.toFixed(1)}</strong>
                    {votes ? <em>{t('title.votes', { n: Number(votes).toLocaleString() })}</em> : null}
                  </span>
                ) : null}
              </div>

              {genres.length ? (
                <div className="titleview__tags">
                  {genres.slice(0, 5).map(genre => (
                    <span key={genre} className="tag">
                      {genre}
                    </span>
                  ))}
                </div>
              ) : null}

              {certification || descriptors.length ? (
                <div className="titleview__tags" role="group" aria-label={t('title.descriptors.label')}>
                  {certification ? (
                    <span className="tag">
                      {t('title.classification')} · {certification}{useUsRating ? ' (US)' : ''}
                    </span>
                  ) : null}
                  {descriptors.length ? descriptors.map(descriptor => (
                    <span key={descriptor} className="tag tag--audio">
                      {t('title.descriptors.' + descriptor)}
                    </span>
                  )) : advisory ? (
                    <span className="tag tag--audio titleview__advisory">
                      {t(`title.ratingAdvice.${advisory}`)}
                    </span>
                  ) : null}
                </div>
              ) : null}

              {detail?.tagline ? <p className="titleview__tagline">“{detail.tagline}”</p> : null}

              {upcoming && title ? (
                <div className="titleview__notice titleview__notice--release" role="status">
                  <CalendarDays size={17} aria-hidden="true" />
                  <span>
                    {t('title.upcomingRelease', {
                      title,
                      date: releaseDate.toLocaleDateString(locale, {
                        day: 'numeric', month: 'long', year: 'numeric'
                      })
                    })}
                  </span>
                </div>
              ) : null}

              <div className="titleview__actions">
                <button
                  type="button"
                  className="btn btn--play"
                  data-tv-start=""
                  data-tv-focus-key="title-play"
                  onClick={() => onPlay?.(item)}
                  disabled={upcoming || restricted}
                  title={restricted ? t('parental.title') : undefined}
                >
                  {upcoming ? (
                    <CalendarDays size={16} aria-hidden="true" />
                  ) : restricted ? (
                    <Lock size={16} />
                  ) : (
                    <Play size={16} fill="currentColor" strokeWidth={0} />
                  )}
                  {upcoming ? t('title.notReleased') : restricted ? t('parental.blockedAction') : t('title.play')}
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  data-tv-start={upcoming || restricted ? '' : undefined}
                  onClick={() => onToggleSaved?.(item)}
                  aria-pressed={saved}
                >
                  {saved ? <Check size={16} /> : <Bookmark size={16} />}
                  {saved ? t('title.inList') : t('title.myList')}
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  onClick={() => (onRoom ? onRoom(item) : null)}
                  disabled={!onRoom}
                  title={t('room.withFriends') || 'Ver con amigos'}
                >
                  <Users size={15} />
                  {t('room.withFriends') || 'Ver con amigos'}
                </button>
                <FavoriteButton item={item} detail={detail} />
                <ShareMenu variant="button" url={shareUrl} title={title} />
              </div>

              {restricted ? (
                <div className="titleview__notice" role="status">
                  <Lock size={14} />
                  <span>{t('parental.inline')}</span>
                </div>
              ) : null}

              {error ? (
                <div className="titleview__error" role="alert">
                  <span>{error}</span>
                  {onRetry ? (
                    <button type="button" onClick={onRetry}>
                      <Loader2 size={14} />
                      {t('title.retry')}
                    </button>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </div>

      <div className="shell titleview__content">
        <div ref={rowRef} className={`titleview__main--row is-${row.mode}${row.low ? ' is-low' : ''}`}>
          {row.mode === 'strip' ? (
            <div className="titleview__column">
              {synopsis}
              {settled ? <AdPanel key="strip" snug creative={AD_CREATIVES.leaderboard} label={t('ads.label')} onEmpty={() => setAdGone(true)} />
                : <div className="adpanel" aria-hidden="true" />}
            </div>
          ) : synopsis}

          {isSeries && seasons.length ? (
            <section
              className={`titleview__block titleview__block--seasons${covers ? ' is-covers' : ''}${seasonRows > 3 ? ' is-long' : ''}`}
              style={row.panel ? { flexBasis: row.panel, flexGrow: row.picks.length || row.mode === 'side' ? 0 : 1 } : undefined}
            >
              <div className="titleview__block-head">
                <h2>{t('title.seasons')}</h2>
                {!row.panel || row.panel > 300 ? (
                  <span>{seasons.length === 1 ? t('title.seasonCountOne') : t('title.seasonCount', { n: seasons.length })}</span>
                ) : null}
              </div>
              <div ref={seasonsRef} className="titleview__seasons" tabIndex={0} aria-label={t('title.seasons')}>
                {seasons.map((season, index) => {
                  const seasonUpcoming = upcoming || isUpcoming(season.air_date);
                  return (
                    <button
                      key={season.number}
                      type="button"
                      className="titleview__season"
                      style={{ gridColumn: `span ${spans[index]}` }}
                      onClick={() => onPlay?.(item, { season: season.number })}
                      disabled={restricted || seasonUpcoming}
                      aria-label={`${t('title.seasons')} ${season.number} · ${t(seasonUpcoming ? 'title.notReleased' : 'title.play')}`}
                    >
                      {covers ? <Art src={tmdbSize(season.poster || poster, 'w342')} eager /> : null}
                      <span className="titleview__season-copy">
                        <span className="titleview__season-num">T{season.number}</span>
                        <span className="titleview__season-count">
                          {seasonUpcoming ? t('title.notReleased') : `${season.count} ${t('watch.episodes')}`}
                        </span>
                      </span>
                      <span className="titleview__season-play">
                        {seasonUpcoming ? <CalendarDays size={13} /> : <Play size={13} fill="currentColor" strokeWidth={0} />}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          ) : null}

          {row.mode === 'side' && !adGone ? (
            settled
              ? <AdPanel key="square" className="titleview__promo" creative={AD_CREATIVES.square} label={t('ads.label')} onEmpty={() => setAdGone(true)} />
              : <div className="adpanel titleview__promo" aria-hidden="true" />
          ) : null}

          {row.mode === 'stack' && settled ? (
            row.picks.length
              ? <Billboard item={picks[0]} names={names} t={t} onOpen={onOpen} slot="sugerida" />
              : <ResponsiveBanner className="titleview__banner" />
          ) : null}

          {row.mode !== 'stack' && row.picks.length ? (
            <div className="titleview__picks">
              {row.picks.map((shape, index) => (picks[index]
                ? <Tile key={picks[index].id} item={picks[index]} shape={shape} names={names} onOpen={onOpen} slot="sugerida" />
                : waiting ? <span key={shape} className={`mv-tile mv-tile--${shape} is-loading`} /> : null))}
            </div>
          ) : null}
        </div>

        {resume.length ? (
          <Rail id="seguir" title={t('history.continue')} tvMode={tvMode} t={t}>
            {resume.map(entry => <Ticket key={mediaKey(entry)} entry={entry} t={t} onResume={onResume} />)}
          </Rail>
        ) : null}

        {waiting || mosaicItems.length >= 5 ? (
          <section className="mv-section" id="relacionados" aria-labelledby="relacionados-titulo">
            <div className="mv-section__head">
              <h2 id="relacionados-titulo">{t('title.related')}</h2>
              {!allRelated && mosaicItems.length >= firstBlocks + 5 ? (
                <button type="button" className="titleview__more mv-glass" onClick={() => setAllRelated(true)}>
                  {t('movies.forward')}
                  <ChevronDown size={17} aria-hidden="true" />
                </button>
              ) : null}
            </div>
            <Bento items={allRelated ? mosaicItems : mosaicItems.slice(0, firstBlocks)} names={names} onOpen={onOpen}
              slot="relacionada" loading={waiting} />
          </section>
        ) : related.length ? (
          <MediaRow id="relacionados" title={t('title.related')} items={related} onOpen={onOpen} limit={20} adEvery={0} />
        ) : null}

        {medium ? <Billboard item={gems[gems.length - 1]} names={names} t={t} onOpen={onOpen} /> : <ResponsiveBanner className="titleview__banner" />}

        {shelvesLoading && !shelves.length ? (
          <MediaRow title="…" loading />
        ) : (
          shelves.map(row => (
            <Shelf key={row.key || row.title} row={row} names={names} t={t} locale={locale} tvMode={tvMode} onOpen={onOpen} />
          ))
        )}
      </div>
    </main>
  );
}
