import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { useI18n } from '../i18n';
import { labelForLang } from '../lib/audioLangs';

// Registros anteriores a la temporada/episodio guardan 0: no se sabe cuál era.
function episodeLabel(item, t) {
  if (item.media !== 'tv') return t('mod.playbackMovie');
  if (!item.season) return '—';
  return t('mod.playbackShort', { s: item.season, e: item.episode || 1 });
}

export default function MissingTitles() {
  const { t } = useI18n();
  const [playback, setPlayback] = useState(false);

  return (
    <div className="mod__missing-panel" id="mod-missing-panel" role="tabpanel" aria-labelledby="mod-missing-tab">
      <div className="mod__tabs" role="group" aria-label={t('mod.missingTitles')}>
        <button type="button" aria-pressed={!playback} className={!playback ? 'is-on' : ''} onClick={() => setPlayback(false)}>
          {t('mod.missingSearches')}
        </button>
        <button type="button" aria-pressed={playback} className={playback ? 'is-on' : ''} onClick={() => setPlayback(true)}>
          {t('mod.missingPlayback')}
        </button>
      </div>
      <MissingTitleList key={String(playback)} playback={playback} />
    </div>
  );
}

function MissingTitleList({ playback }) {
  const { t, locale } = useI18n();
  const [items, setItems] = useState([]);
  const [next, setNext] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const request = useRef(null);
  const languages = useMemo(
    () => typeof Intl.DisplayNames === 'function' ? new Intl.DisplayNames([locale], { type: 'language' }) : null,
    [locale]
  );

  const load = useCallback(async (before = null) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError(false);
    try {
      const params = new URLSearchParams();
      if (before) params.set('before', before);
      if (playback) params.set('kind', 'playback');
      const response = await fetch(`/api/mod/catalog-misses?${params}`, {
        credentials: 'same-origin',
        signal: controller.signal
      });
      if (!response.ok) throw new Error('missing_titles');
      const data = await response.json();
      if (!data.ok || !Array.isArray(data.items)) throw new Error('missing_titles');
      if (controller.signal.aborted) return;
      // El orden cambia si alguien busca entre una página y otra: nada sale dos veces.
      setItems(current => before
        ? [...current, ...data.items.filter(item => !current.some(other => other.id === item.id))]
        : data.items);
      setNext(data.next ?? null);
    } catch {
      if (!controller.signal.aborted) setError(true);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [playback]);

  useEffect(() => {
    load();
    return () => request.current?.abort();
  }, [load]);

  return (
    <div className="mod__list" aria-busy={loading}>
      {items.length ? (
        <table className={`mod__missing-table${playback ? ' mod__missing-table--playback' : ''}`}>
          <thead>
            <tr>
              <th scope="col">{t(playback ? 'mod.playbackTitle' : 'mod.missingTitle')}</th>
              {playback ? <th scope="col">{t('mod.playbackEpisode')}</th> : null}
              {playback ? <th scope="col">{t('mod.playbackYear')}</th> : null}
              <th scope="col">{t(playback ? 'mod.playbackLanguage' : 'mod.missingLanguage')}</th>
              {playback ? <th scope="col">{t('mod.playbackPeople')}</th> : null}
            </tr>
          </thead>
          <tbody>
            {items.map(item => (
              <tr key={item.id}>
                <td dir="auto">{item.title}</td>
                {playback ? <td>{episodeLabel(item, t)}</td> : null}
                {playback ? <td>{item.year || '—'}</td> : null}
                {playback
                  ? <td title={labelForLang(item.language, t)}>{item.language}</td>
                  : <td>{languages?.of(item.language) || item.language}</td>}
                {playback ? <td data-label={t('mod.playbackPeople')}>{item.people}</td> : null}
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {loading ? (
        <div className="mod__state"><Loader2 size={18} className="mod__spin" /></div>
      ) : error ? (
        <div className="mod__state">
          <p role="alert">{t('mod.loadError')}</p>
          <button type="button" className="mod__btn" onClick={() => load(next)}>{t('common.retry')}</button>
        </div>
      ) : next ? (
        <div className="mod__state">
          <button type="button" className="mod__btn" onClick={() => load(next)}>{t('mod.more')}</button>
        </div>
      ) : !items.length ? (
        <p className="mod__state">{t(playback ? 'mod.missingPlaybackEmpty' : 'mod.missingEmpty')}</p>
      ) : null}
    </div>
  );
}
