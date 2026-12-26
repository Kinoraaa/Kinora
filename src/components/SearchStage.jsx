import { Layers3, Play, Shuffle, Sparkles } from 'lucide-react';
import AccountButton from './AccountButton';
import GradientASCII from './GradientASCII';
import NotificationBell from './NotificationBell';
import PromptBar from './PromptBar';
import RiseTitle from './RiseTitle';
import LiteToggle from './LiteToggle';
import TvModeToggle from './TvModeToggle';
import { TvRemoteButton } from './TvRemoteHost';
import { useT } from '../i18n';
import { mediaKey } from '../lib/media';
import { tmdbSize } from '../lib/tmdbImage';
import { useTvMode } from '../lib/tvMode';
import './SearchStage.css';

const CHIP_LIMIT = 6;

export default function SearchStage({
  suggestions = [],
  suggestionsLoading = false,
  busy = false,
  canShuffle = false,
  onSubmit,
  onStop,
  onOpen,
  onList,
  onSagas,
  onHistory,
  hasContinue = false,
  onBrowse,
  onTv,
  onShuffle,
  dubLang,
  onDubLangChange,
  smart,
  onSmartChange
}) {
  const t = useT();
  const { active: tvMode, lite } = useTvMode();
  const chips = suggestions.slice(0, CHIP_LIMIT);

  return (
    <main className="stage view">
      <div className="stage__sky" aria-hidden="true">
        {!lite && <div className="stage__art">
          <GradientASCII
            shape="horizon"
            colors={['#0a2a8f', '#7cc4ff', '#dce8ff', '#0a1ea0']}
            gradientOpacity={0.62}
            glyphOpacity={0.42}
            glow={0.4}
            density={0.52}
            softness={0.62}
            speed={0.7}
            mouseInteraction={false}
            clickEffect="none"
          />
        </div>}
        <div className="stage__stars" />
        <div className="stage__glow" />
      </div>

      <div className="stage__account">
        <TvModeToggle />
        <TvRemoteButton />
        <LiteToggle />
        <NotificationBell onOpen={onOpen} />
        <AccountButton onList={onList} onHistory={onHistory} />
      </div>

      <div className="stage__inner">
        <span className="stage__badge">
          <Sparkles size={13} />
          {t('home.badge')}
        </span>

        {lite ? <h1 className="stage__title">{t('home.title')}</h1> : <RiseTitle text={t('home.title')} className="stage__title" />}
        <p className="stage__sub">{t('home.subtitle')}</p>

        <div className="stage__bar">
          <PromptBar
            placeholder={t('search.placeholder')}
            sources={[]}
            commands={[]}
            busy={busy}
            onSend={onSubmit}
            onStop={onStop}
            width={780}
            radius={20}
            maxRows={4}
            background="rgba(21, 66, 186, 0.55)"
            menuBackground="rgba(6, 22, 86, 0.96)"
            color="#eaf2ff"
            sparkColor="#8ab8ff"
            className="stage__prompt"
            lang={dubLang}
            onLangChange={onDubLangChange}
            smart={smart}
            onSmartChange={onSmartChange}
          />
        </div>

        {chips.length ? (
          <div className="stage__chips" aria-label={t('nav.surprise')}>
            {chips.map(item => (
              <button
                key={mediaKey(item)}
                type="button"
                className="stage__chip"
                data-tv-focus-key={`suggestion-${mediaKey(item)}`}
                onClick={() => onOpen?.(item)}
                title={item.title}
              >
                {item.poster ? <img src={tmdbSize(item.poster, 'w92')} alt="" loading="lazy" decoding="async" /> : null}
                <span className="stage__chip-title">{item.title}</span>
                <small>
                  {item.kind === 'tv' ? t('home.series') : item.kind === 'anime' ? 'Anime' : t('home.movies')}
                </small>
              </button>
            ))}
          </div>
        ) : suggestionsLoading ? <div className="stage__chips stage__chips--loading" aria-hidden="true" /> : null}

        <div className="stage__quick">
          {tvMode && hasContinue && (
            <button type="button" className="stage__quick-btn" data-tv-start="" onClick={onHistory}>
              <Play size={14} aria-hidden="true" />
              {t('history.continue')}
            </button>
          )}
          <button type="button" className="stage__quick-btn" onClick={() => onSagas()}>
            <Layers3 size={14} aria-hidden="true" />
            {t('sagas.title')}
          </button>
          <button type="button" className="stage__quick-btn" data-tv-start="" onClick={() => onBrowse?.('movie')}>
            {t('home.movies')}
          </button>
          <button type="button" className="stage__quick-btn" onClick={() => onBrowse?.('tv')}>
            {t('home.series')}
          </button>
          <button type="button" className="stage__quick-btn" onClick={onTv}>
            <Play size={13} fill="currentColor" strokeWidth={0} />
            {t('home.tv')}
          </button>
          <button type="button" className="stage__quick-btn" onClick={onShuffle} disabled={!canShuffle}>
            <Shuffle size={14} />
            {t('home.shuffle')}
          </button>
        </div>
      </div>

      <p className="stage__foot">{t('home.foot')}</p>
    </main>
  );
}
