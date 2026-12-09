import { forwardRef, useEffect, useId, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Cake,
  Clapperboard,
  Film,
  Gem,
  MailOpen,
  Megaphone,
  MoonStar,
  PartyPopper,
  Projector,
  RadioTower,
  Trophy,
  Users
} from 'lucide-react';
import { useT } from '../i18n';
import { MEDALS, achievementIcon, metalStyle } from '../lib/achievements';
import { loadBadgeFont } from '../lib/profile';
import './Achievements.css';

const ICONS = { Cake, Clapperboard, Film, Gem, MailOpen, Megaphone, MoonStar, PartyPopper, Projector, RadioTower, Users };
const CX = 32;
const CY = 29;

/** Polígono regular (o estrella si `inner`) centrado en la medalla. */
function polygon(points, radius, inner = 0, rotate = -90) {
  const steps = inner ? points * 2 : points;
  return Array.from({ length: steps }, (_, index) => {
    const r = inner && index % 2 ? inner : radius;
    const angle = ((rotate + (index * 360) / steps) * Math.PI) / 180;
    return `${(CX + r * Math.cos(angle)).toFixed(2)},${(CY + r * Math.sin(angle)).toFixed(2)}`;
  }).join(' ');
}

function MedalShape({ def, ...props }) {
  switch (def.shape) {
    case 'hex':
      return <polygon points={polygon(6, 24, 0, def.rotate ?? -90)} {...props} />;
    case 'octagon':
      return <polygon points={polygon(8, 24, 0, def.rotate ?? -90)} {...props} />;
    case 'diamond':
      return <polygon points={polygon(4, 26, 0, -90)} {...props} />;
    case 'star':
      return <polygon points={polygon(def.points ?? 5, 26, def.points ? 19 : 15)} {...props} strokeLinejoin="round" />;
    case 'rosette':
      return <polygon points={polygon(def.petals ?? 12, 25, 21.5)} {...props} strokeLinejoin="round" />;
    case 'shield':
      return (
        <path
          d={def.inverted
            ? 'M32 4 L53 10 C53 27 50 43 32 55 C14 43 11 27 11 10 Z'
            : 'M32 4 L54 12 V29 C54 42 45 51 32 55 C19 51 10 42 10 29 V12 Z'}
          {...props}
          strokeLinejoin="round"
        />
      );
    default:
      return <circle cx={CX} cy={CY} r={24} {...props} />;
  }
}

/** Medalla vectorial propia: cinta, aro metálico, esmalte y emblema. */
function SvgMedal({ id, size }) {
  const def = MEDALS[id];
  const uid = useId().replace(/:/g, '');
  const Icon = ICONS[def.icon] || Trophy;
  const [light, face, edge] = def.metal;
  const [enamelLight, enamelDark] = def.enamel;
  const inner = `translate(${CX} ${CY}) scale(.74) translate(${-CX} ${-CY})`;
  return (
    <svg className="ach-svg" viewBox="0 0 64 64" width={size} height={size} aria-hidden="true">
      <defs>
        <linearGradient id={`${uid}m`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={light} />
          <stop offset=".35" stopColor={face} />
          <stop offset=".55" stopColor={light} />
          <stop offset=".8" stopColor={face} />
          <stop offset="1" stopColor={edge} />
        </linearGradient>
        <radialGradient id={`${uid}e`} cx=".38" cy=".3" r=".85">
          <stop offset="0" stopColor={enamelLight} />
          <stop offset="1" stopColor={enamelDark} />
        </radialGradient>
        <linearGradient id={`${uid}r`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor={def.ribbon[0]} />
          <stop offset="1" stopColor={def.ribbon[1]} />
        </linearGradient>
      </defs>
      <path d="M21 44 L16 62 L23 58 L27 63 L31 47 Z M43 44 L48 62 L41 58 L37 63 L33 47 Z" fill={`url(#${uid}r)`} stroke={edge} strokeWidth=".8" />
      <MedalShape def={def} fill={`url(#${uid}m)`} stroke={edge} strokeWidth="1.4" />
      <g transform={inner}>
        <MedalShape def={def} fill={`url(#${uid}e)`} stroke={light} strokeOpacity=".55" strokeWidth="1.6" />
      </g>
      <Icon x={CX - 10} y={CY - 10} width={20} height={20} color={light} strokeWidth={2.1} />
      <path d={`M${CX - 15} ${CY - 13} Q${CX} ${CY - 22} ${CX + 15} ${CY - 13}`} fill="none" stroke="#fff" strokeOpacity=".45" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

/** Medalla de un logro (sin interacción). */
export function MedalImage({ id, size = 64 }) {
  const src = achievementIcon(id);
  if (src) {
    return <img src={src} width={size} height={size} alt="" loading="lazy" decoding="async" draggable={false} />;
  }
  return MEDALS[id] ? <SvgMedal id={id} size={size} /> : <Trophy size={Math.round(size * 0.42)} aria-hidden="true" />;
}

const TIP_GAP = 10;

/**
 * Medallones de logros junto al nombre. Al pasar el cursor (o enfocar/tocar)
 * brillan, dan un pequeño salto y muestran el nombre del logro en un tooltip
 * flotante (portal: la tarjeta recorta su contenido por los efectos).
 */
const AchievementMedals = forwardRef(function AchievementMedals({ items, className = '' }, ref) {
  const t = useT();
  const [tip, setTip] = useState(null);

  useEffect(() => {
    if (!tip) return undefined;
    const hide = () => setTip(null);
    window.addEventListener('scroll', hide, true);
    window.addEventListener('resize', hide);
    return () => {
      window.removeEventListener('scroll', hide, true);
      window.removeEventListener('resize', hide);
    };
  }, [tip]);

  if (!items?.length) return null;

  const show = (event, badge) => {
    loadBadgeFont();
    const box = event.currentTarget.getBoundingClientRect();
    const below = box.top < 96;
    const half = Math.min(130, window.innerWidth / 2 - 12);
    setTip({
      badge,
      below,
      x: Math.min(window.innerWidth - half - 12, Math.max(half + 12, box.left + box.width / 2)),
      y: below ? box.bottom + TIP_GAP : box.top - TIP_GAP
    });
  };
  const hide = () => setTip(null);

  return (
    <>
      <ul ref={ref} className={`ach-medals ${className}`} aria-label={t('profile.achievements')}>
        {items.map(badge => {
          const name = t(`profile.badges.${badge.id}`);
          return (
            <li key={badge.id}>
              <button
                type="button"
                className={`ach-medal ach-metal--${badge.id}`}
                style={metalStyle(badge.id)}
                aria-label={badge.rank ? `${name} · #${badge.rank}` : name}
                aria-describedby={tip?.badge.id === badge.id ? 'ach-tip' : undefined}
                onPointerEnter={event => event.pointerType === 'mouse' && show(event, badge)}
                onPointerLeave={hide}
                onFocus={event => show(event, badge)}
                onBlur={hide}
                onClick={event => (tip?.badge.id === badge.id ? hide() : show(event, badge))}
              >
                <MedalImage id={badge.id} size={40} />
              </button>
            </li>
          );
        })}
      </ul>
      {tip
        ? createPortal(
            <div
              id="ach-tip"
              role="tooltip"
              className={`ach-tip ach-metal--${tip.badge.id}${tip.below ? ' is-below' : ''}`}
              style={{ ...metalStyle(tip.badge.id), left: tip.x, top: tip.y }}
            >
              <strong>
                {t(`profile.badges.${tip.badge.id}`)}
                {tip.badge.rank ? <small> #{tip.badge.rank}</small> : null}
              </strong>
              <span>{t(`profile.badges.${tip.badge.id}Hint`)}</span>
            </div>,
            document.body
          )
        : null}
    </>
  );
});

export default AchievementMedals;
