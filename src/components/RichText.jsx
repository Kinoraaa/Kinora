/**
 * Texto de comentarios con minutos (22:17 / 1:02:33) que saltan en el
 * reproductor y @menciones de usuarios que existen. Todo se arma con nodos de
 * React: nunca se inyecta HTML.
 */

const TOKEN_RE = /(?<![\w:@])(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)(?![\w:])|(?<![\w@])@([A-Za-z0-9_.]{2,19}[A-Za-z0-9_])/g;

export const seekTo = seconds => {
  window.dispatchEvent(new CustomEvent('kinora:seek', { detail: { seconds }, cancelable: true }));
};

const openProfile = username => {
  window.dispatchEvent(new CustomEvent('kinora:profile', { detail: { username } }));
};

export default function RichText({ text, mentions = {}, seekable = true }) {
  const value = String(text || '');
  const out = [];
  let last = 0;
  for (const match of value.matchAll(TOKEN_RE)) {
    const [raw, hours, minutes, seconds, handle] = match;
    let node = null;
    if (handle) {
      const name = mentions[handle.toLowerCase()];
      if (name) {
        node = (
          <button
            key={match.index}
            type="button"
            className="rich__mention"
            title={name}
            onClick={() => openProfile(handle.toLowerCase())}
          >
            {raw}
          </button>
        );
      }
    } else if (seekable) {
      const total = Number(hours || 0) * 3600 + Number(minutes) * 60 + Number(seconds);
      node = (
        <button key={match.index} type="button" className="rich__time" onClick={() => seekTo(total)}>
          {raw}
        </button>
      );
    }
    if (!node) continue;
    if (match.index > last) out.push(value.slice(last, match.index));
    out.push(node);
    last = match.index + raw.length;
  }
  if (last < value.length) out.push(value.slice(last));
  return out;
}
