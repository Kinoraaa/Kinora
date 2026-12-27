import { useMemo } from 'react';
import ChromaGrid from './ChromaGrid';
import AdPanel, { ResponsiveBanner } from './AdPanel';
import { AD_CREATIVES, useMediaQuery } from '../lib/ads';
import { toChromaItem } from '../lib/media';
import { useT } from '../i18n';
import './HistoryView.css';

function progressLabel(entry) {
  const d = Number(entry.duration) || 0;
  const t = Number(entry.currentTime) || 0;
  if (d <= 0) return '';
  const pct = Math.min(99, Math.max(1, Math.round((t / d) * 100)));
  return `${pct}%`;
}

function toCard(entry, index, kindLabel) {
  const base = toChromaItem(
    {
      id: entry.id,
      media: entry.media,
      kind: entry.kind || entry.media,
      title: entry.title,
      poster: entry.poster,
      backdrop: entry.backdrop,
      year: entry.year,
    },
    index,
    kindLabel
  );
  const ep =
    entry.media === 'tv' && entry.episode
      ? `T${entry.season || 1} · E${entry.episode}`
      : '';
  return {
    ...base,
    subtitle: [ep, progressLabel(entry)].filter(Boolean).join(' · ') || base.subtitle,
    __progress: entry.duration > 0 ? Math.min(1, entry.currentTime / entry.duration) : 0,
    __entry: entry,
  };
}

export default function HistoryView({
  continueItems = [],
  historyItems = [],
  onOpen,
  onClear,
}) {
  const t = useT();
  const wide = useMediaQuery('(min-width: 720px)');
  const kindOf = item =>
    item?.kind === 'tv' || item?.media === 'tv'
      ? t('home.series')
      : item?.kind === 'anime'
        ? 'Anime'
        : t('home.movies');

  const continueCards = useMemo(
    () => continueItems.map((e, i) => toCard(e, i, kindOf(e))),
    [continueItems, t]
  );
  const historyCards = useMemo(
    () => historyItems.map((e, i) => toCard(e, i, kindOf(e))),
    [historyItems, t]
  );

  const openEntry = card => {
    const entry = card?.__entry || card;
    if (!entry?.id) return;
    onOpen?.(entry);
  };

  const empty = !continueCards.length && !historyCards.length;

  return (
    <main className="history view">
      <div className="shell">
        <header className="history__head">
          <span className="eyebrow">{t('history.eyebrow')}</span>
          <div className="history__title-row">
            <h1 className="history__title">{t('history.title')}</h1>
            {historyItems.length > 0 ? (
              <button type="button" className="history__clear" onClick={onClear}>
                {t('history.clear')}
              </button>
            ) : null}
          </div>
        </header>

        <AdPanel
          snug
          className="history__promo"
          creative={wide ? AD_CREATIVES.leaderboard : AD_CREATIVES.mobile}
          label={t('ads.label')}
        />

        {empty ? (
          <div className="history__empty">
            <p>{t('history.empty')}</p>
          </div>
        ) : null}

        {continueCards.length > 0 ? (
          <section className="history__section" aria-label={t('history.continue')}>
            <h2 className="history__section-title">{t('history.continue')}</h2>
            <ChromaGrid items={continueCards} onSelect={openEntry} aspectRatio="2 / 3" theme="site" columns={6} minCardWidth={148} />
          </section>
        ) : null}

        {historyCards.length > 0 ? (
          <section className="history__section" aria-label={t('history.all')}>
            <h2 className="history__section-title">{t('history.all')}</h2>
            <ChromaGrid items={historyCards} onSelect={openEntry} aspectRatio="2 / 3" theme="site" columns={6} minCardWidth={148} />
          </section>
        ) : null}

        {continueCards.length > 0 || historyCards.length > 0 ? <ResponsiveBanner className="history__end-ad" /> : null}
      </div>
    </main>
  );
}