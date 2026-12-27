import { isUpcoming } from '../lib/release';
import { pathFor } from '../lib/routes';
import { useT } from '../i18n';
import AnimatedList from './AnimatedList';
import RubberSegment from './RubberSegment';

/** La saga al lado del video: como los episodios de una serie. `brief` deja solo el anterior y el siguiente. */
export default function SagaQueue({ queue, onOrder, onPick, lite, brief = false }) {
  const t = useT();
  const { entries, index, slug, order } = queue;
  const start = brief ? Math.max(0, Math.min(index - 1, entries.length - 3)) : 0;
  const shown = brief ? entries.slice(start, start + 3) : entries;
  const items = shown.map((entry, at) => ({
    id: entry.id,
    entry,
    href: pathFor({ name: isUpcoming(entry.release) ? 'title' : 'watch', item: entry }, t),
    image: entry.thumbnail,
    imageLoading: 'lazy',
    title: `${start + at + 1} · ${entry.title}`,
    description: [entry.year, t(`sagas.${entry.format}`), entry.note && t(`sagas.${entry.note}`)].filter(Boolean).join(' · '),
    meta: isUpcoming(entry.release) ? t('sagas.upcoming') : undefined
  }));
  return (
    <section className="watch__saga" aria-label={t(`sagas.entries.${slug}.name`)}>
      <div className="watch__side-head">
        <div>
          <span className="eyebrow">{t('sagas.title')}</span>
          <h2>{t(`sagas.entries.${slug}.name`)}</h2>
        </div>
        <span className="watch__side-count">{t('watch.of', { i: index + 1, n: entries.length })}</span>
      </div>
      {brief ? null : (
        <RubberSegment
          className="watch__segment"
          items={['release', 'chronological'].map(value => ({ value, label: t(`sagas.${value}`) }))}
          value={order}
          onChange={onOrder}
          trackColor="rgba(120, 175, 255, 0.08)"
          thumbColor="#2f6bdd"
          textColor="rgba(220, 235, 255, 0.62)"
          activeTextColor="#ffffff"
          size="md"
          radius={11}
          inset={3}
          aria-label={t('sagas.order')}
        />
      )}
      <AnimatedList
        key={`${slug}-${order}-${entries[index].id}`}
        items={items}
        onItemSelect={({ entry }) => entry.id !== entries[index].id && onPick(entry)}
        ariaLabel={t('sagas.order')}
        initialSelectedIndex={index - start}
        selectOnHover={false}
        animation={lite ? 'none' : 'pop'}
        theme="dark"
        frame={false}
        width="100%"
        maxHeight={brief ? 'none' : 470}
        radius={12}
        gap={6}
        displayScrollbar={false}
        className="watch__episodes animated-list--episodes"
      />
    </section>
  );
}
