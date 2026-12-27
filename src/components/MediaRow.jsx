import { useId } from 'react';
import { ArrowRight } from 'lucide-react';
import ChromaGrid from './ChromaGrid';
import { Rail } from './Showcase';
import { toChromaItem } from '../lib/media';
import { useTvMode } from '../lib/tvMode';
import { useT } from '../i18n';
import './MediaRow.css';

/** Fila de fichas de Kinora: el título y las flechas arriba, y las carátulas de borde a borde. */
export default function MediaRow({
  id,
  title,
  items = [],
  onOpen,
  onSeeAll,
  limit = 12,
  loading = false,
  /** Una ficha de anuncio cada N títulos (0 = sin anuncios). */
  adEvery = 10,
}) {
  const t = useT();
  const { active: tvMode } = useTvMode();
  const autoId = useId();

  const kindOf = item =>
    item?.kind === 'tv' ? t('home.series') : item?.kind === 'anime' ? 'Anime' : t('home.movies');
  const list = items.slice(0, limit).map((item, index) => toChromaItem(item, index, kindOf(item)));
  if (!loading && !list.length) return null;

  const more = onSeeAll ? (
    <button type="button" className="mrow__all" onClick={onSeeAll}>
      {t('common.more')}
      <ArrowRight size={15} />
    </button>
  ) : null;

  return (
    <Rail id={id || autoId} title={title} className="mrow showcase" tvMode={tvMode} t={t} action={more}>
      {loading ? (
        <div className="mrow__loading" aria-busy="true" aria-label={t('common.loading')}>
          {Array.from({ length: 12 }, (_, index) => (
            <span key={index} className="mrow__skeleton" aria-hidden="true" />
          ))}
        </div>
      ) : (
        <ChromaGrid
          items={list}
          theme="site"
          columns={list.length}
          minCardWidth={140}
          aspectRatio="2 / 3"
          cardRadius={16}
          radius={260}
          gap={14}
          grayscale={0}
          dim={0.04}
          onSelect={onOpen}
          adEvery={adEvery}
          className="mrow__grid"
        />
      )}
    </Rail>
  );
}
