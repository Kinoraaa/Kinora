// Reacciones de las salas privadas. Viajan selladas, como cualquier mensaje: el servidor no sabe que lo son.
// Dentro del sobre van en `r`: a qué mensaje, con qué emoji y si se pone o se quita.

const EMOJI = /^(?=.*\p{Extended_Pictographic})[^\s<>&"'`\w]{1,12}$/u;

export const reactionBody = (id, emoji, on) => ({ m: id, e: emoji, x: on ? 1 : 0 });

/** Lo que trae un sobre ya abierto; null si no es una reacción bien formada. */
export function readReaction(inner) {
  const r = inner?.r;
  if (!r || !Number.isSafeInteger(r.m) || typeof r.e !== 'string' || !EMOJI.test(r.e)) return null;
  return { to: r.m, emoji: r.e, on: r.x === 1 };
}

/** Junta cada reacción con su mensaje. De cada persona vale la última que mandó por emoji. */
export function withReactions(messages, uid = '') {
  const marks = new Map();
  for (const { id, uid: who, reaction } of [...messages].filter(m => m.reaction).sort((a, b) => a.id - b.id)) {
    if (!reaction.to || reaction.to >= id) continue;
    if (!marks.has(reaction.to)) marks.set(reaction.to, new Map());
    const byEmoji = marks.get(reaction.to);
    if (!byEmoji.has(reaction.emoji)) byEmoji.set(reaction.emoji, new Set());
    byEmoji.get(reaction.emoji)[reaction.on ? 'add' : 'delete'](who);
  }
  return messages.filter(m => !m.reaction).map(m => {
    const list = [...(marks.get(m.id) || [])].filter(([, who]) => who.size).map(([e, who]) => ({ e, n: who.size, me: who.has(uid) }));
    return list.length ? { ...m, reactions: list } : m;
  });
}
