import { useEffect, useId, useState } from 'react';
import { CalendarDays, ChevronDown } from 'lucide-react';
import { useI18n } from '../i18n';

export default function TvChannelGuide({ channelId }) {
  const { locale, t } = useI18n();
  const headingId = useId();
  const [programmes, setProgrammes] = useState([]);
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    const controller = new AbortController();
    let refresh;

    async function load() {
      try {
        const response = await fetch(`/api/tv/guide?channel=${encodeURIComponent(channelId)}`, {
          credentials: 'omit',
          signal: controller.signal
        });
        if (response.ok) {
          const data = await response.json();
          if (Array.isArray(data.programmes)) {
            setProgrammes(data.programmes);
            setNow(Date.now());
          }
        }
      } catch {
        // An unavailable guide should never interrupt the player.
      } finally {
        if (!controller.signal.aborted) refresh = window.setTimeout(load, 120_000);
      }
    }

    load();
    return () => {
      controller.abort();
      window.clearTimeout(refresh);
    };
  }, [channelId]);

  useEffect(() => {
    const nextChange = programmes
      .flatMap(({ starts_at, ends_at }) => [starts_at, ends_at])
      .map(seconds => seconds * 1000)
      .filter(time => time > now)
      .reduce((first, time) => Math.min(first, time), Infinity);
    if (!Number.isFinite(nextChange)) return undefined;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, nextChange - Date.now()));
    return () => window.clearTimeout(timer);
  }, [now, programmes]);

  const current = programmes.find(({ starts_at, ends_at }) => starts_at * 1000 <= now && ends_at * 1000 > now);
  const upcoming = programmes.filter(({ starts_at }) => starts_at * 1000 > now);
  const [next, ...later] = upcoming;
  if (!current && !next) return null;

  const hours = new Intl.DateTimeFormat(locale, { hour: 'numeric', minute: '2-digit' });
  const dateAndHours = new Intl.DateTimeFormat(locale, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
  const today = new Date(now).toDateString();
  const showTime = seconds => {
    const date = new Date(seconds * 1000);
    const format = date.toDateString() === today ? hours : dateAndHours;
    return <time dateTime={date.toISOString()}>{format.format(date)}</time>;
  };

  return (
    <section className="tv-guide" aria-labelledby={headingId}>
      <h2 id={headingId}><CalendarDays size={17} aria-hidden="true" />{t('tv.guideTitle')}</h2>
      <div className="tv-guide__cards">
        {[current, next].map((item, index) => item && (
          <div className={index === 0 ? 'tv-guide__slot tv-guide__slot--current' : 'tv-guide__slot'} key={item.starts_at}>
            <span className="tv-guide__label">{t(index === 0 ? 'tv.guideNow' : 'tv.guideNext')}</span>
            <strong>{item.title}</strong>
            <span className="tv-guide__time">
              {showTime(item.starts_at)}{item.ends_at ? <> – {showTime(item.ends_at)}</> : null}
            </span>
          </div>
        ))}
      </div>
      {later.length > 0 && (
        <details className="tv-guide__later">
          <summary>{t('tv.guideMore')} <ChevronDown size={15} aria-hidden="true" /></summary>
          <ul>
            {later.map(item => <li key={item.starts_at}>{showTime(item.starts_at)}<span>{item.title}</span></li>)}
          </ul>
        </details>
      )}
    </section>
  );
}
