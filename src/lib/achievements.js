/** Logros: catálogo visual, eventos y avisos al servidor. */
import { useEffect } from 'react';

/** Fundadores: medallas ilustradas (webp). */
const FOUNDER_ICONS = new Set(['pioneer', 'veteran', 'mythic']);

/**
 * Medallas propias del resto: cada una con forma, metal, esmalte e ícono únicos.
 * metal: [brillo, cara, borde] · enamel: [claro, oscuro] · ribbon: [a, b]
 */
export const MEDALS = {
  marathon100: { shape: 'rosette', icon: 'Clapperboard', metal: ['#fff1b8', '#f5a623', '#8a4b06'], enamel: ['#3b1d08', '#170900'], ribbon: ['#ff7a1a', '#ffd166'] },
  tv77: { shape: 'hex', icon: 'RadioTower', metal: ['#d9fbff', '#3fd0e6', '#0d6f80'], enamel: ['#062a3a', '#020f18'], ribbon: ['#18b6d9', '#7af0ff'] },
  streak7: { shape: 'circle', icon: 'MoonStar', metal: ['#ffe2b0', '#ff8a3d', '#8f2c06'], enamel: ['#2a0f2e', '#0f0414'], ribbon: ['#ff4d3d', '#ffb347'] },
  comments100: { shape: 'shield', icon: 'Megaphone', metal: ['#ffd6f6', '#ee6fd2', '#7a1d66'], enamel: ['#2b0a2c', '#120313'], ribbon: ['#d63fbf', '#ff9fe8'] },
  cult_comment: { shape: 'star', icon: 'Gem', metal: ['#efe0ff', '#a978ff', '#4b1d9a'], enamel: ['#1b0d3a', '#0a0418'], ribbon: ['#7d4dff', '#d5b8ff'] },
  likes100: { shape: 'octagon', icon: 'PartyPopper', metal: ['#ffd9e1', '#ff5f7e', '#8c1530'], enamel: ['#33071a', '#14020a'], ribbon: ['#ff2e63', '#ffa3b5'] },
  full_room: { shape: 'diamond', icon: 'Users', metal: ['#dcffd9', '#5fd46a', '#1f6b26'], enamel: ['#0a2a12', '#031006'], ribbon: ['#2fb84a', '#a6ff9c'] },
  admin_like: { shape: 'shield', icon: 'Projector', metal: ['#d4fff3', '#2fd1a6', '#0b6b55'], enamel: ['#03261f', '#010e0b'], ribbon: ['#12a884', '#8affdf'], inverted: true },
  feedback: { shape: 'octagon', icon: 'MailOpen', metal: ['#dbe8ff', '#5b8cff', '#1d3c99'], enamel: ['#0b1838', '#040916'], ribbon: ['#3b6bff', '#a8c2ff'], rotate: 22.5 },
  favorites100: { shape: 'rosette', icon: 'Film', metal: ['#ffe0d6', '#e2483d', '#7a120c'], enamel: ['#2e0806', '#110201'], ribbon: ['#c2182b', '#ff8a7a'], petals: 16 },
  anniversary: { shape: 'star', icon: 'Cake', metal: ['#ffffff', '#d9dde8', '#6b7287'], enamel: ['#20202c', '#0b0b12'], ribbon: ['#f5c542', '#fff4c2'], points: 8 }
};

/** Variables CSS del metal (tooltip, alerta y brillo) para las medallas propias. */
export function metalStyle(id) {
  const def = MEDALS[id];
  if (!def) return undefined;
  const [highlight, face, edge] = def.metal;
  return { '--metal-highlight': highlight, '--metal-face': face, '--metal-edge': edge, '--metal-glow': face };
}

/** La campana publica aquí los logros cuya alerta animada falta por mostrar. */
export const CELEBRATE_EVENT = 'kinora:achievements-celebrate';
/** Pide a la campana revisar ya (tras comentar, guardar favoritas…). */
export const CHECK_EVENT = 'kinora:achievements-check';

/** Medallas ilustradas (webp) que ya existían, reutilizadas para los logros nuevos. */
const ICON_FILES = {
  marathon100: 'titles100',
  comments100: 'titles50',
  anniversary: 'titles50',
  streak7: 'titles25',
  cult_comment: 'titles25',
  admin_like: 'titles10',
  feedback: 'titles10',
  favorites100: 'movies25',
  tv77: 'movies25',
  likes100: 'series25',
  full_room: 'series25',
  // Logros retirados que aún aparecen en notificaciones viejas.
  titles10: 'titles10', titles25: 'titles25', titles50: 'titles50', titles100: 'titles100',
  movies25: 'movies25', series25: 'series25', comments10: 'titles10', comments50: 'titles50', favorites25: 'series25'
};

export const achievementIcon = id => {
  const file = FOUNDER_ICONS.has(id) ? id : ICON_FILES[id];
  return file ? `${import.meta.env.BASE_URL}achievements/${file}.webp` : '';
};

export const requestAchievementCheck = () => window.dispatchEvent(new Event(CHECK_EVENT));

export function markAchievementsSeen(ids) {
  if (!ids?.length) return;
  fetch('/api/achievements/seen', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ids }),
    credentials: 'same-origin'
  }).catch(() => {});
}

const TV_PULSE_MS = 60_000;

/**
 * Cuenta las horas de TV en vivo para «Antena eterna»: cada minuto, si el video
 * del canal se está reproduciendo con la pestaña visible, avisa al servidor (que
 * solo acredita el tiempo real transcurrido entre avisos).
 */
export function useLiveTvPulse(enabled, selector = '.tv__screen video') {
  useEffect(() => {
    if (!enabled) return undefined;
    let sent = 0;
    const tick = () => {
      const video = document.querySelector(selector);
      if (!video || video.paused || video.ended || video.readyState < 3 || document.hidden) return;
      sent += 1;
      fetch('/api/achievements/tv', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(() => {
          // Cada media hora se revisa la campana por si cayó el logro.
          if (sent % 30 === 0) requestAchievementCheck();
        })
        .catch(() => {});
    };
    const timer = window.setInterval(tick, TV_PULSE_MS);
    return () => window.clearInterval(timer);
  }, [enabled, selector]);
}
