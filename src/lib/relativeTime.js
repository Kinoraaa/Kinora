import { useMemo } from 'react';
import { useI18n } from '../i18n';

/** «hace 3 días» según el idioma de la interfaz; recibe segundos Unix. */
export function useRelativeTime() {
  const { locale } = useI18n();
  return useMemo(() => {
    let formatter = null;
    try {
      formatter = new Intl.RelativeTimeFormat(locale || 'es', { numeric: 'auto' });
    } catch {
      formatter = null;
    }
    const units = [
      ['year', 31536000],
      ['month', 2592000],
      ['week', 604800],
      ['day', 86400],
      ['hour', 3600],
      ['minute', 60]
    ];
    return stamp => {
      const seconds = Number(stamp || 0);
      if (!seconds) return '';
      const diff = seconds - Date.now() / 1000;
      for (const [unit, size] of units) {
        if (Math.abs(diff) >= size) {
          return formatter ? formatter.format(Math.round(diff / size), unit) : `${Math.round(-diff / size)} ${unit}`;
        }
      }
      return formatter ? formatter.format(Math.round(diff), 'second') : 'now';
    };
  }, [locale]);
}
