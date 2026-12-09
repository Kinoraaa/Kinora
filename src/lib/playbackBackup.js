const RETRY_MS = 30_000;

export function trackPlaybackBackup({ signal, container, onUpdate }) {
  let backup;
  let clock;
  let timer;
  let pending;
  let failures = 0;
  let selected = false;

  function setClock(renewal) {
    if (!renewal?.ticket) {
      clock = null;
      return;
    }
    const now = performance.now();
    clock = {
      ticket: renewal.ticket,
      due: now + renewal.due_in * 1000,
      expires: renewal.expires_in === null ? null : now + renewal.expires_in * 1000,
      retry: now + (renewal.retry_in || 0) * 1000,
    };
  }

  function isPlaying() {
    const video = container?.querySelector('video');
    return video && !video.paused && !video.ended;
  }

  function schedule() {
    window.clearTimeout(timer);
    if (selected || signal.aborted || !clock || clock.expires === null || failures >= 2) return;
    if (document.visibilityState !== 'visible' || !isPlaying()) return;
    const delay = Math.max(clock.due, clock.retry) - performance.now();
    timer = window.setTimeout(() => {
      if (document.visibilityState === 'visible' && isPlaying()) refresh(true);
    }, Math.max(0, delay));
  }

  function refresh(background, allowSelected = false) {
    if (!clock || signal.aborted || (selected && !allowSelected)) return null;
    if (pending) return pending;
    const now = performance.now();
    if (now < clock.retry || now + 500 < clock.due) return null;
    pending = fetch('/api/stream/backup', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      referrerPolicy: 'same-origin', priority: background ? 'low' : 'auto',
      headers: { 'X-Kinora-Backup': clock.ticket },
    })
      .then(async response => {
        const next = await response.json();
        if (signal.aborted || (selected && !allowSelected)) return;
        if (response.ok && next.ok && next.streams?.length) {
          backup = { ...backup, streams: next.streams, renewal: next.renewal };
          setClock(next.renewal);
          failures = 0;
          onUpdate(backup);
        } else {
          failures += 1;
          if (next.renewal) setClock(next.renewal);
          else if (clock) clock.retry = performance.now() + RETRY_MS;
        }
      })
      .catch(() => {
        failures += 1;
        if (clock) clock.retry = performance.now() + RETRY_MS;
      })
      .finally(() => {
        pending = null;
        schedule();
      });
    return pending;
  }

  function dispose() {
    window.clearTimeout(timer);
    container?.removeEventListener('playing', schedule, true);
    container?.removeEventListener('pause', schedule, true);
    document.removeEventListener('visibilitychange', schedule);
  }

  container?.addEventListener('playing', schedule, true);
  container?.addEventListener('pause', schedule, true);
  document.addEventListener('visibilitychange', schedule);
  signal.addEventListener('abort', dispose, { once: true });

  return {
    set(payload) {
      backup = payload;
      setClock(payload.renewal);
      onUpdate(payload);
      schedule();
    },
    async take() {
      if (!backup || signal.aborted) return null;
      // In-progress refreshes are shared. A still-valid URL can start immediately.
      const now = performance.now();
      if (clock && clock.expires !== null && clock.expires <= now + 5000) {
        await refresh(false);
      }
      if (signal.aborted || (clock && clock.expires !== null && clock.expires <= performance.now())) return null;
      selected = true;
      window.clearTimeout(timer);
      return backup;
    },
    async recover() {
      if (!selected || signal.aborted) return null;
      const previous = backup?.streams[0]?.url;
      await refresh(false, true);
      if (signal.aborted || !backup || backup.streams[0]?.url === previous) return null;
      return backup;
    },
  };
}
