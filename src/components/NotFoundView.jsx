import { Film, Home, Layers, Tv } from 'lucide-react';
import MediaRow from './MediaRow';
import AdPanel from './AdPanel';
import { AD_CREATIVES, useMediaQuery } from '../lib/ads';
import { useT } from '../i18n';
import './NotFoundView.css';

// Si el leaderboard no llega se prueban formatos más bajos antes de retirar el panel.
const TOP_FALLBACKS = [AD_CREATIVES.halfBanner, AD_CREATIVES.mobile];

// Filas de /api/home que se recomiendan, en este orden.
const ROWS = [
  ['trending', 'notFound.rows.movies'],
  ['tv', 'notFound.rows.series'],
  ['top', 'notFound.rows.top']
];

/**
 * Enlace que no existe: mensaje, accesos directos y recomendaciones de la
 * portada (mismas filas y anuncios que la ficha) para no dejar al usuario
 * en un callejón sin salida.
 */
export default function NotFoundView({ home, onOpen, onHome, onBrowse, onSagas, onTv }) {
  const t = useT();
  const wide = useMediaQuery('(min-width: 720px)');
  const rows = home?.rows ?? [];
  const loading = !home;
  const shown = ROWS.map(([key, label]) => ({ key, label, row: rows.find(row => row.key === key) })).filter(
    entry => loading || entry.row?.items?.length
  );

  return (
    <main className="notfound view">
      {/* Panel alargado arriba, como en «Mi lista». */}
      <div className="shell notfound__ad">
        <AdPanel
          snug
          creative={wide ? AD_CREATIVES.leaderboard : AD_CREATIVES.mobile}
          fallbacks={wide ? TOP_FALLBACKS : []}
          fillTimeout={15000}
          label={t('ads.label')}
        />
      </div>

      <section className="shell notfound__hero" aria-labelledby="notfound-title">
        <div className="notfound__code" aria-hidden="true">
          <span>4</span>
          <span className="notfound__reel">
            <img src="/assets/kinora-logo.svg" alt="" className="notfound__logo" />
          </span>
          <span>4</span>
        </div>
        <p className="notfound__eyebrow">{t('notFound.eyebrow')}</p>
        <h1 id="notfound-title" className="notfound__title">{t('notFound.title')}</h1>
        <p className="notfound__text">{t('notFound.text')}</p>
        <nav className="notfound__actions" aria-label={t('notFound.shortcuts')}>
          <button type="button" className="btn btn--play" onClick={() => onHome()}>
            <Home size={16} />
            {t('nav.home')}
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => onBrowse('movie')}>
            <Film size={16} />
            {t('footer.movies')}
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => onBrowse('tv')}>
            <Tv size={16} />
            {t('footer.series')}
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => onSagas()}>
            <Layers size={16} />
            {t('sagas.title')}
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => onTv()}>
            <Tv size={16} />
            {t('footer.tv')}
          </button>
        </nav>
      </section>

      <div className="shell notfound__rows">
        <h2 className="notfound__rows-title">{t('notFound.recommended')}</h2>
        {shown.map(({ key, label, row }) => (
          <MediaRow
            key={key}
            title={t(label)}
            items={row?.items ?? []}
            loading={loading}
            onOpen={onOpen}
            onSeeAll={key === 'top' ? null : () => onBrowse(key === 'tv' ? 'tv' : 'movie')}
            limit={20}
            adEvery={10}
          />
        ))}
      </div>
    </main>
  );
}
