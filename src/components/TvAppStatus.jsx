import { useEffect, useState } from 'react';
import { useT } from '../i18n';

/** Solo en la app de TV: si este televisor busca sus videos o los pide al servidor, y por qué. */
export default function TvAppStatus({ className }) {
  const t = useT();
  const [status, setStatus] = useState(null);
  useEffect(() => {
    let alive = true;
    window.kinoraTv?.status().then(found => { if (alive) setStatus(found); });
    return () => { alive = false; };
  }, []);
  if (!status) return null;
  return (
    <p className={className}>
      <strong>{t('tvApp.title')}: {t(status.local ? 'tvApp.local' : status.limit ? 'tvApp.server' : 'tvApp.starting')}</strong>
      {status.limit ? <><br />{t(`tvApp.${status.limit}`)}</> : null}
      <br />
      {[status.model, `Android ${status.android}`, `${status.memory} GB RAM`, `Kinora ${status.version}`].join(' · ')}
    </p>
  );
}
