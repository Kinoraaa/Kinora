import { useEffect, useRef, useState } from 'react';
import {
  ArrowLeft, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, FastForward, Home, Minus, Play, Pause, Plus, Rewind,
  Search, Tv, Unlink, VolumeX
} from 'lucide-react';
import { useT } from '../i18n';
import { createPhoneLink, forgetPhonePair, phonePair } from '../lib/tvRemote';
import './RemoteControl.css';

const REPEAT_AFTER = 420;
const REPEAT_EVERY = 170;

/** `/control`: el celular convertido en el control del televisor que mostró el QR. */
export default function RemoteControl() {
  const t = useT();
  const [pair, setPair] = useState(phonePair);
  const [tv, setTv] = useState({ status: 'connecting' });
  const [text, setText] = useState('');
  const link = useRef(null);
  const hold = useRef(0);

  useEffect(() => {
    document.title = `${t('remote.pageTitle')} — Kinora`;
  }, [t]);

  // Escanear otro QR con esta página abierta solo cambia lo que va detrás de «#».
  useEffect(() => {
    const change = () => { if (window.location.hash.length > 1) setPair(phonePair()); };
    window.addEventListener('hashchange', change);
    return () => window.removeEventListener('hashchange', change);
  }, []);

  useEffect(() => {
    if (!pair) return undefined;
    setTv({ status: 'connecting' });
    const current = createPhoneLink(pair, setTv);
    link.current = current;
    return () => {
      current.stop();
      clearInterval(hold.current);
      clearTimeout(hold.current);
    };
  }, [pair]);

  const press = (key, value) => {
    navigator.vibrate?.(12);
    link.current?.press(key, value);
  };
  const release = () => {
    clearTimeout(hold.current);
    clearInterval(hold.current);
  };
  const button = (key, label, icon, { repeat = false, className = '' } = {}) => (
    <button type="button" className={`control__key ${className}`} aria-label={label}
      onPointerDown={event => {
        if (event.button) return;
        release();
        press(key);
        if (repeat) hold.current = setTimeout(() => { hold.current = setInterval(() => press(key), REPEAT_EVERY); }, REPEAT_AFTER);
      }}
      onPointerUp={release} onPointerCancel={release} onPointerLeave={release}
      onContextMenu={event => event.preventDefault()}
      onClick={event => { if (event.detail === 0) press(key); /* teclado o lector de pantalla */ }}>
      {icon}
    </button>
  );
  const forget = () => {
    if (tv.status === 'online') link.current?.press('bye');
    forgetPhonePair();
    setPair(null);
  };

  if (!pair || tv.status === 'unlinked') {
    return (
      <main className="control control--empty">
        <img src="/assets/kinora-logo.svg" alt="Kinora" width={64} height={64} />
        <h1>{t('remote.emptyTitle')}</h1>
        <p>{t(pair ? 'remote.unlinked' : 'remote.emptyText')}</p>
        <a className="control__home" href="/">{t('remote.goKinora')}</a>
      </main>
    );
  }

  const online = tv.status === 'online';
  return (
    <main className="control">
      <header className="control__head">
        <img src="/assets/kinora-logo.svg" alt="Kinora" width={30} height={30} />
        <p className="control__status" role="status" data-on={online || undefined}>
          <Tv size={16} aria-hidden="true" />
          <span>{online ? tv.title || t('remote.connected') : t(tv.status === 'offline' ? 'remote.offline' : 'remote.connecting')}</span>
        </p>
        <button type="button" className="control__unlink" aria-label={t('remote.unlink')} title={t('remote.unlink')} onClick={forget}>
          <Unlink size={18} aria-hidden="true" />
        </button>
      </header>

      <form className="control__search" role="search" onSubmit={event => {
        event.preventDefault();
        if (!text.trim()) return;
        press('text', text.trim().slice(0, 120));
        setText('');
        event.currentTarget.querySelector('input').blur();
      }}>
        <input type="search" enterKeyHint="search" maxLength={120} value={text} onChange={event => setText(event.target.value)}
          placeholder={t('remote.search')} aria-label={t('remote.search')} />
        <button type="submit" aria-label={t('remote.searchSend')}><Search size={20} aria-hidden="true" /></button>
      </form>

      <div className="control__pad">
        {button('up', t('remote.up'), <ChevronUp size={34} />, { repeat: true, className: 'control__up' })}
        {button('left', t('remote.left'), <ChevronLeft size={34} />, { repeat: true, className: 'control__left' })}
        {button('ok', 'OK', 'OK', { className: 'control__ok' })}
        {button('right', t('remote.right'), <ChevronRight size={34} />, { repeat: true, className: 'control__right' })}
        {button('down', t('remote.down'), <ChevronDown size={34} />, { repeat: true, className: 'control__down' })}
      </div>

      <div className="control__row">
        {button('back', t('remote.back'), <ArrowLeft size={24} />)}
        {button('home', t('remote.home'), <Home size={24} />)}
        {button('mute', t('remote.mute'), <VolumeX size={24} />)}
      </div>
      <div className="control__row">
        {button('rewind', t('remote.rewind'), <Rewind size={24} />, { repeat: true })}
        {button('playpause', t('remote.playPause'), tv.playing ? <Pause size={28} /> : <Play size={28} />, { className: 'control__play' })}
        {button('forward', t('remote.forward'), <FastForward size={24} />, { repeat: true })}
      </div>
      <div className="control__rockers">
        <div className="control__rocker">
          {button('voldown', t('remote.volumeDown'), <Minus size={22} />, { repeat: true })}
          <span aria-hidden="true">VOL</span>
          {button('volup', t('remote.volumeUp'), <Plus size={22} />, { repeat: true })}
        </div>
        <div className="control__rocker">
          {button('chdown', t('remote.channelDown'), <ChevronDown size={22} />)}
          <span aria-hidden="true">CH</span>
          {button('chup', t('remote.channelUp'), <ChevronUp size={22} />)}
        </div>
      </div>
    </main>
  );
}
