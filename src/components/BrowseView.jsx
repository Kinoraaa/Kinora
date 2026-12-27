import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, Loader2, SlidersHorizontal, Sparkles, X } from 'lucide-react';
import ChromaGrid from './ChromaGrid';
import SmartAvatar from './SmartAvatar';
import FilterSelect from './FilterSelect';
import { toChromaItem } from '../lib/media';
import { isRestrictedTitle } from '../lib/parental';
import { useSettings } from '../lib/settings';
import { useI18n, useT } from '../i18n';
import './BrowseView.css';

/** Género de terror en TMDB: el modo seguro no lo ofrece ni lo muestra. */
const HORROR_GENRE = 27;

/** Categorías fijas de TMDB (se piden al backend por su clave). */
const CATEGORIES = [
  { key: 'popular', labelKey: 'filters.catPopular' },
  { key: 'trending', labelKey: 'filters.catTrending' },
  { key: 'top_rated', labelKey: 'filters.catTopRated' },
  { key: 'now', labelKey: 'filters.catNew' }
];

const YEARS = [
  { value: 'this', labelKey: 'filters.yearThis' },
  { value: '2020s', labelKey: 'filters.year2020' },
  { value: '2010s', labelKey: 'filters.year2010' },
  { value: '2000s', labelKey: 'filters.year2000' },
  { value: '1990s', labelKey: 'filters.year1990' },
  { value: '1980s', labelKey: 'filters.year1980' }
];

const RATINGS = [
  { value: '8', labelKey: 'filters.rating8' },
  { value: '7', labelKey: 'filters.rating7' },
  { value: '6', labelKey: 'filters.rating6' }
];

const SORTS = [
  { value: 'popularity', labelKey: 'filters.sortPopularity' },
  { value: 'rating', labelKey: 'filters.sortRating' },
  { value: 'newest', labelKey: 'filters.sortNewest' },
  { value: 'oldest', labelKey: 'filters.sortOldest' }
];

const LANGS = [
  { value: 'es', labelKey: 'filters.langEs' },
  { value: 'en', labelKey: 'filters.langEn' },
  { value: 'ja', labelKey: 'filters.langJa' },
  { value: 'ko', labelKey: 'filters.langKo' }
];

const EMPTY_FILTERS = {
  category: 'popular',
  genre: '',
  year: '',
  rating: '',
  sort: 'popularity',
  lang: ''
};

const CURRENT_YEAR = new Date().getFullYear();

const yearValue = value => (value === 'this' ? String(CURRENT_YEAR) : value || '');

export default function BrowseView({
  eyebrow,
  title,
  description,
  count,
  items = [],
  loading = false,
  error = '',
  onOpen,
  onLoadMore,
  hasMore = false,
  loadingMore = false,
  emptyTitle,
  emptyText,
  suggestions = [],
  onSuggestion,
  action = null,
  promo = null,
  /** Anuncio al final de las fichas (Mi lista). */
  endPromo = null,
  /** 'movie' | 'tv' | null para listados, o searchType para búsquedas. */
  media = null,
  searchType = null,
  filters = EMPTY_FILTERS,
  onFiltersChange = null,
  /** Modo inteligente: { refine, onRefine }. El mensaje va en `description`. */
  assistant = null,
  /** Portada propia encima del catálogo (Películas): el título de abajo deja de ser el principal. */
  lead = null
}) {
  const t = useT();
  const { locale } = useI18n();
  const { settings } = useSettings();
  const parental = Boolean(settings.parental);
  const [genres, setGenres] = useState([]);
  // Los filtros que no son categoría viven plegados para no tapar el catálogo.
  const [advanced, setAdvanced] = useState(false);
  const active = { ...EMPTY_FILTERS, ...(filters || {}) };
  const searching = searchType !== null;
  const showFilters = Boolean(media || searching) && typeof onFiltersChange === 'function';
  const genreMedia = media || (searchType === 'all' ? 'all' : searchType === 'movie' ? 'movie' : 'tv');

  // Los nombres de género los traduce TMDB al idioma de la interfaz: se piden
  // una vez por idioma y tipo, y así no hay que mantener 20 listas a mano.
  useEffect(() => {
    if (!showFilters) return undefined;
    let cancelled = false;
    setGenres([]);
    const sources = genreMedia === 'all' ? ['movie', 'tv'] : [genreMedia];
    Promise.all(sources.map(async source => {
      const res = await fetch(`/api/genres?media=${source}&lang=${encodeURIComponent(locale || 'es-MX')}`);
      return res.ok ? (await res.json()).genres ?? [] : [];
    }))
      .then(lists => {
        const unique = new Map(lists.flat().map(genre => [genre.id, genre]));
        if (!cancelled) setGenres([...unique.values()]);
      })
      .catch(() => {
        if (!cancelled) setGenres([]);
      });
    return () => {
      cancelled = true;
    };
  }, [genreMedia, locale, showFilters]);

  const kindOf = item => (item?.kind === 'tv' ? t('home.series') : item?.kind === 'anime' ? 'Anime' : t('home.movies'));
  // El servidor ya filtra, pero una página pedida antes de activar el modo
  // seguro no se puede quedar en pantalla con una ficha de terror.
  const visibleItems = parental ? items.filter(item => !isRestrictedTitle(null, item)) : items;
  const cards = visibleItems.map((item, index) => toChromaItem(item, index, kindOf(item)));

  // Categoría "Estrenos": en series equivale a emisión actual (on_the_air).
  const categoryKey = key => {
    if (key !== 'now') return key;
    return media === 'tv' ? 'on_the_air' : 'upcoming';
  };

  const patch = next => {
    if (!onFiltersChange) return;
    const merged = { ...active, ...next };
    if (next.category && next.category !== active.category) merged.category = next.category;
    onFiltersChange(merged);
  };

  const changedFromDefault = useMemo(
    () =>
      Boolean(
        active.genre ||
        active.year ||
        active.rating ||
        active.lang ||
        (active.sort && active.sort !== 'popularity') ||
        (active.category && active.category !== 'popular')
      ),
    [active]
  );

  // Cuántos filtros avanzados hay puestos: se muestra como contador en el botón.
  const advancedCount =
    [active.genre, active.year, active.rating, active.lang].filter(Boolean).length +
    (active.sort && active.sort !== 'popularity' ? 1 : 0);

  const clear = () => onFiltersChange?.({
    ...EMPTY_FILTERS,
    ...(searching ? { type: 'all', audio: 'all' } : {})
  });
  const canClear = changedFromDefault || (searching && (
    searchType !== 'all' || (active.audio && active.audio !== 'all')
  ));

  const anyLabel = t('filters.any');
  const yearOptions = YEARS.map(option => ({ value: option.value, label: t(option.labelKey) }));
  const yearCurrent = active.year ? (active.year === String(CURRENT_YEAR) ? 'this' : active.year) : '';
  const genreOptions = genres
    .filter(genre => !(parental && Number(genre.id) === HORROR_GENRE))
    .map(genre => ({ value: String(genre.id), label: genre.name }));

  return (
    <main className={`browse view${lead ? ' browse--lead' : ''}`}>
      {lead}
      <div className="shell" id={lead ? 'catalogo' : undefined}>
        <header className={`browse__head${assistant ? ' browse__head--smart' : ''}`}>
          {lead ? <h2 className="browse__title">{title}</h2> : (
            <>
              <span className="eyebrow">
                {assistant ? <SmartAvatar awake busy={loading} /> : null}
                {eyebrow ?? t('search.eyebrow')}
              </span>
              <h1 className="browse__title">{title}</h1>
            </>
          )}
          {description ? (
            <p className="browse__desc" aria-live={assistant ? 'polite' : undefined}>{description}</p>
          ) : null}

          <div className="browse__meta">
            {typeof count === 'number' ? (
              <span className="browse__count">
                {count === 1 ? t('browse.countOne') : t('browse.count', { n: count })}
              </span>
            ) : null}
            {assistant?.refine?.map(label => (
              <button
                key={label}
                type="button"
                className="browse__refine"
                disabled={loading}
                onClick={() => assistant.onRefine(label)}
              >
                {label}
              </button>
            ))}
            {action}
          </div>
        </header>

        {promo}

        {showFilters ? (
          <section className="browse__filters" role="search" aria-label={t('filters.title')}>
            <div className="browse__filters-head">
              {searching ? (
                <div className="browse__chips" role="group" aria-label={t('search.eyebrow')}>
                  {['all', 'movie', 'tv', 'anime'].map(type => (
                    <button
                      key={type}
                      type="button"
                      aria-pressed={searchType === type}
                      className={`browse__chip${searchType === type ? ' is-active' : ''}`}
                      onClick={() => {
                        if (searchType !== type) patch({ type, genre: '' });
                      }}
                    >
                      {t(`types.${type}`)}
                    </button>
                  ))}
                </div>
              ) : (
                <div className="browse__chips" role="tablist" aria-label={t('filters.category')}>
                {CATEGORIES.map(category => (
                  <button
                    key={category.key}
                    type="button"
                    role="tab"
                    aria-selected={categoryKey(active.category) === categoryKey(category.key)}
                    className={`browse__chip${
                      categoryKey(active.category) === categoryKey(category.key) ? ' is-active' : ''
                    }`}
                    onClick={() => patch({ category: category.key })}
                  >
                    {t(category.labelKey)}
                  </button>
                ))}
                </div>
              )}

              <div className="browse__filters-tools">
                {canClear ? (
                  <button type="button" className="browse__filters-clear" onClick={clear}>
                    <X size={13} />
                    {t('filters.clear')}
                  </button>
                ) : null}
                <button
                  type="button"
                  className={`browse__adv${advanced ? ' is-open' : ''}${advancedCount ? ' has-active' : ''}`}
                  aria-expanded={advanced}
                  aria-controls="browse-advanced"
                  onClick={() => setAdvanced(value => !value)}
                >
                  <SlidersHorizontal size={14} />
                  <span>{t('filters.advanced')}</span>
                  {advancedCount ? <span className="browse__adv-count">{advancedCount}</span> : null}
                  <ChevronDown size={14} className="browse__adv-caret" aria-hidden />
                </button>
              </div>
            </div>

            {advanced ? (
              <div className="browse__filters-row" id="browse-advanced">
                <FilterSelect
                  label={t('filters.genre')}
                  value={active.genre}
                  options={genreOptions}
                  onChange={value => patch({ genre: value })}
                  anyLabel={anyLabel}
                  disabled={!genres.length}
                />
                <FilterSelect
                  label={t('filters.year')}
                  value={yearCurrent}
                  options={yearOptions}
                  onChange={value => patch({ year: yearValue(value) })}
                  anyLabel={anyLabel}
                />
                <FilterSelect
                  label={t('filters.rating')}
                  value={active.rating}
                  options={RATINGS.map(option => ({ value: option.value, label: t(option.labelKey) }))}
                  onChange={value => patch({ rating: value })}
                  anyLabel={anyLabel}
                />
                <FilterSelect
                  label={t('filters.sort')}
                  value={active.sort || 'popularity'}
                  options={SORTS.map(option => ({ value: option.value, label: t(option.labelKey) }))}
                  onChange={value => patch({ sort: value })}
                  anyLabel={anyLabel}
                />
                <FilterSelect
                  label={t('filters.language')}
                  value={active.lang}
                  options={LANGS.map(option => ({ value: option.value, label: t(option.labelKey) }))}
                  onChange={value => patch({ lang: value })}
                  anyLabel={anyLabel}
                />
              </div>
            ) : null}
          </section>
        ) : null}

        {error ? (
          <div className="browse__notice" role="alert">
            <span>{error}</span>
          </div>
        ) : null}

        {loading ? (
          <div className="browse__skeleton" aria-busy="true" aria-label={t('common.loading')}>
            {Array.from({ length: 12 }, (_, index) => (
              <span key={index} />
            ))}
          </div>
        ) : cards.length ? (
          <div className="browse__grid">
            <ChromaGrid
              items={cards}
              theme="site"
              columns={6}
              minCardWidth={148}
              aspectRatio="2 / 3"
              cardRadius={16}
              radius={260}
              gap={8}
              grayscale={0}
              dim={0.04}
              onSelect={onOpen}
            />
            {endPromo}
          </div>
        ) : (
          !error && (
            <div className="browse__empty">
              <span className="browse__empty-icon">
                <Sparkles size={22} />
              </span>
              <h2>{emptyTitle ?? t('browse.emptyTitle')}</h2>
              <p>{emptyText ?? t('browse.emptyText')}</p>
              {suggestions.length ? (
                <div className="browse__suggestions">
                  {suggestions.map(text => (
                    <button key={text} type="button" onClick={() => onSuggestion?.(text)}>
                      {text}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          )
        )}

        {hasMore ? (
          <div className="browse__more">
            <button type="button" className="btn btn--info" onClick={onLoadMore} disabled={loadingMore}>
              {loadingMore ? <Loader2 className="spin" size={16} /> : null}
              {loadingMore ? t('browse.loadingMore') : t('browse.loadMore')}
            </button>
          </div>
        ) : null}
      </div>
    </main>
  );
}
