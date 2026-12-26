import { useEffect, useState } from 'react';

const PERSONAL_WAIT = 4000;

/**
 * Sugerencias de la portada, quietas mientras se miran.
 *
 * Con sesión llegaban las generales y segundos después las personales ocupaban su sitio: quien
 * iba a pulsar un título abría el que acababa de ponerse ahí. Se espera a las personales y, si
 * tardan, esa visita se queda con las generales.
 *
 * `personal` es null mientras no hay respuesta; `scope` cambia con la cuenta, el idioma o el
 * modo seguro, que sí obligan a elegir de nuevo.
 */
export function pickSuggestions({ general, personal, wantsPersonal, late }) {
  if (wantsPersonal && !personal && !late) return null;
  if (wantsPersonal && personal?.length) return personal;
  return general.length ? general : null;
}

export function useSteadySuggestions({ visible, scope, general, personal, wantsPersonal }) {
  const [shown, setShown] = useState(null);
  const [late, setLate] = useState(null);
  const current = shown?.scope === scope ? shown.items : null;

  useEffect(() => {
    if (!visible || !wantsPersonal) return undefined;
    const timer = window.setTimeout(() => setLate(scope), PERSONAL_WAIT);
    return () => {
      window.clearTimeout(timer);
      setLate(null);
    };
  }, [visible, scope, wantsPersonal]);

  // Las nuevas se ponen con la portada cerrada: al volver ya están y el foco de la TV las encuentra.
  useEffect(() => {
    if (visible && current) return;
    const items = pickSuggestions({ general, personal, wantsPersonal, late: late === scope });
    if (items && items !== current) setShown({ scope, items });
  }, [visible, current, scope, general, personal, wantsPersonal, late]);

  return current;
}
