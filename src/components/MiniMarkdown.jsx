import { Fragment, useState } from 'react';
import './MiniMarkdown.css';

/**
 * Markdown reducido y seguro para la bio (sin HTML ni enlaces):
 * # títulos, **negrita**, *cursiva*, __subrayado__, ~~tachado~~, `código`, ||spoiler||, > cita y listas.
 */
const INLINE = [
  ['code', /`([^`\n]+)`/],
  ['spoiler', /\|\|([^|\n]+)\|\|/],
  ['strong', /\*\*([^*\n]+)\*\*/],
  ['u', /__([^_\n]+)__/],
  ['s', /~~([^~\n]+)~~/],
  ['em', /\*([^*\n]+)\*|(?<!\w)_([^_\n]+)_(?!\w)/]
];

function Spoiler({ children }) {
  const [shown, setShown] = useState(false);
  return (
    <span
      role="button"
      tabIndex={0}
      className={`md__spoiler${shown ? ' is-shown' : ''}`}
      onClick={() => setShown(true)}
      onKeyDown={e => (e.key === 'Enter' || e.key === ' ') && setShown(true)}
    >
      {children}
    </span>
  );
}

// `leaf` convierte los tramos de texto plano (p. ej. @menciones y minutos clicables).
const plain = (text, key, leaf) =>
  !text ? [] : leaf ? [<Fragment key={`${key}t`}>{leaf(text)}</Fragment>] : [text];

function inline(text, key = 'i', leaf = null) {
  let best = null;
  for (const [tag, re] of INLINE) {
    const m = re.exec(text);
    if (m && (!best || m.index < best.m.index)) best = { tag, m };
  }
  if (!best) return plain(text, key, leaf);
  const { tag, m } = best;
  const inner = m[1] ?? m[2] ?? '';
  const before = text.slice(0, m.index);
  const after = text.slice(m.index + m[0].length);
  const k = `${key}-${m.index}`;
  let node;
  if (tag === 'code') node = <code key={k}>{inner}</code>;
  else if (tag === 'spoiler') node = <Spoiler key={k}>{inline(inner, k, leaf)}</Spoiler>;
  else {
    const Tag = tag;
    node = <Tag key={k}>{inline(inner, k, leaf)}</Tag>;
  }
  return [...plain(before, `${k}b`, leaf), node, ...inline(after, `${k}a`, leaf)];
}

export default function MiniMarkdown({ text, className = '', leaf = null, style = undefined }) {
  const blocks = [];
  let list = null;
  const flush = () => {
    if (list) blocks.push(list);
    list = null;
  };
  String(text || '')
    .split('\n')
    .forEach((line, i) => {
      const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
      const ordered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
      if (bullet || ordered) {
        const type = bullet ? 'ul' : 'ol';
        if (!list || list.type !== type) {
          flush();
          list = { list: true, type, items: [], key: i };
        }
        list.items.push(inline((bullet || ordered)[1], `l${i}`, leaf));
        return;
      }
      flush();
      const heading = /^(#{1,3})\s+(.*)$/.exec(line);
      const quote = /^>\s?(.*)$/.exec(line);
      if (heading)
        blocks.push(
          <strong key={i} className={`md__h md__h${heading[1].length}`}>
            {inline(heading[2], `h${i}`, leaf)}
          </strong>
        );
      else if (quote) blocks.push(<blockquote key={i}>{inline(quote[1], `q${i}`, leaf)}</blockquote>);
      else if (line.trim()) blocks.push(<p key={i}>{inline(line, `p${i}`, leaf)}</p>);
      else blocks.push(<span key={i} className="md__gap" />);
    });
  flush();
  return (
    <div className={`md ${className}`} style={style}>
      {blocks.map(b =>
        b.list ? (
          <b.type key={`list${b.key}`}>
            {b.items.map((item, j) => (
              <li key={j}>{item}</li>
            ))}
          </b.type>
        ) : (
          b
        )
      )}
    </div>
  );
}
