import { useEffect, useRef, useState } from 'react';
import './EmojiPicker.css';

// Selección corta y sin librerías: los emojis son texto, así que no se carga
// ninguna imagen de terceros.
const GROUPS = [
  { icon: '😀', items: '😀 😃 😄 😁 😆 😅 🤣 😂 🙂 😉 😊 😇 🥰 😍 🤩 😘 😋 😛 😜 🤪 😎 🤓 🥳 😏 😒 🙄 😬 😮‍💨 🤥 😌 😔 😪 😴 😷 🤒 🤯 🥵 🥶 😵 🤠 🥸 😕 😟 🙁 😮 😯 😲 😳 🥺 😦 😧 😨 😰 😥 😢 😭 😱 😖 😣 😞 😓 😩 😫 🥱 😤 😡 😠 🤬 😈 💀 🤡 👻 👽 🤖 💩' },
  { icon: '👍', items: '👍 👎 👌 🤌 ✌️ 🤞 🤟 🤘 🤙 👈 👉 👆 👇 👋 🤚 ✋ 🖖 👏 🙌 👐 🤲 🙏 🤝 💪 🫶 👀 🧠 🫡 🤗 🤭 🤫 🤔 🫠' },
  { icon: '❤️', items: '❤️ 🧡 💛 💚 💙 💜 🖤 🤍 🤎 💔 ❣️ 💕 💞 💓 💗 💖 💘 💝 💯 💢 💥 💫 💦 💨 🔥 ✨ ⭐ 🌟 ⚡ 🎉 🎊 🎈' },
  { icon: '🍿', items: '🍿 🎬 🎥 📺 🎞️ 🎟️ 🎮 🎧 🎵 🎶 🎤 📱 💻 🕹️ 🏆 🥇 ⚽ 🏀 🍕 🍔 🌮 🍟 🍩 🍪 🍫 🍦 ☕ 🧃 🥤 🍺 🍷' },
  { icon: '🐶', items: '🐶 🐱 🐭 🐹 🐰 🦊 🐻 🐼 🐨 🐯 🦁 🐮 🐷 🐸 🐵 🐔 🐧 🐦 🦄 🐝 🦋 🐢 🐍 🐙 🦈 🐬 🌸 🌹 🌻 🌈 ☀️ 🌙 ❄️ ☔' }
].map(group => ({ ...group, items: group.items.split(' ') }));

export default function EmojiPicker({ onPick, onClose, label = 'Emojis' }) {
  const [tab, setTab] = useState(0);
  const rootRef = useRef(null);

  useEffect(() => {
    const onDown = event => {
      if (!rootRef.current?.contains(event.target)) onClose?.();
    };
    const onKey = event => {
      if (event.key !== 'Escape') return;
      // Que el Escape cierre solo el selector y no el panel que lo contiene.
      event.preventDefault();
      onClose?.();
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  return (
    <div className="emoji-picker" ref={rootRef} role="dialog" aria-label={label}>
      <div className="emoji-picker__tabs" role="tablist">
        {GROUPS.map((group, index) => (
          <button
            key={group.icon}
            type="button"
            role="tab"
            aria-selected={tab === index}
            className={tab === index ? 'is-active' : undefined}
            onClick={() => setTab(index)}
          >
            {group.icon}
          </button>
        ))}
      </div>
      <div className="emoji-picker__grid">
        {GROUPS[tab].items.map(emoji => (
          <button key={emoji} type="button" onClick={() => onPick(emoji)} aria-label={emoji}>
            {emoji}
          </button>
        ))}
      </div>
    </div>
  );
}
