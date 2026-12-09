const FIRST_FRAME_TIMEOUT = 2500;

function connectWorker(canvas, onFirstFrame, fallback) {
  let worker;
  try {
    worker = new Worker(new URL('./flame-worker.js', import.meta.url), { type: 'module' });
    let offscreen = canvas.transferControlToOffscreen();
    worker.addEventListener('error', fallback, { once: true });
    worker.addEventListener('messageerror', fallback, { once: true });
    worker.addEventListener('message', ({ data }) => {
      if (data === 'painted') onFirstFrame();
    });
    return {
      update(state) {
        try {
          if (offscreen) {
            worker.postMessage({ canvas: offscreen, state }, [offscreen]);
            offscreen = null;
          } else {
            worker.postMessage({ state });
          }
        } catch {
          fallback();
        }
      },
      stop: () => worker.terminate(),
    };
  } catch {
    worker?.terminate();
    return null;
  }
}

export function mountCanvasFlame(host, initialOptions) {
  const card = host.parentElement;
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  let visible = typeof IntersectionObserver !== 'function';
  let options = initialOptions;
  let renderer;
  let stopped = false;
  let onMainThread = false;
  let painted = false;
  let firstFrameTimer;

  function clearFirstFrameTimer() {
    clearTimeout(firstFrameTimer);
    firstFrameTimer = undefined;
  }

  function onFirstFrame() {
    if (stopped) return;
    painted = true;
    host.dataset.painted = '';
    clearFirstFrameTimer();
  }

  function addCanvas() {
    const canvas = document.createElement('canvas');
    host.replaceChildren(canvas);
    return canvas;
  }

  function getState() {
    return {
      cssWidth: host.clientWidth,
      cssHeight: host.clientHeight,
      cardWidth: card.clientWidth,
      cardHeight: card.clientHeight,
      sidePadding: -host.offsetLeft,
      topPadding: -host.offsetTop,
      radius: Number.parseFloat(getComputedStyle(card).borderTopLeftRadius) || 0,
      visible: visible && !document.hidden,
      reducedMotion: motion.matches,
      paused: options.paused,
      color: options.color,
      density: window.devicePixelRatio || 1,
    };
  }

  function update() {
    if (stopped || !renderer) return;
    const state = getState();
    renderer.update(state);
    if (!onMainThread && !painted && state.visible && state.cssWidth && state.cssHeight) {
      firstFrameTimer ??= setTimeout(useMainThread, FIRST_FRAME_TIMEOUT);
    } else {
      clearFirstFrameTimer();
    }
  }

  function useMainThread(event) {
    event?.preventDefault();
    if (stopped || onMainThread) return;
    onMainThread = true;
    clearFirstFrameTimer();
    delete host.dataset.painted;
    renderer?.stop();
    renderer = null;
    // A transferred canvas cannot be reused by the main thread.
    const canvas = addCanvas();
    import('./canvas2d.js').then(({ createFlameRenderer }) => {
      if (stopped) return;
      renderer = createFlameRenderer(canvas, onFirstFrame);
      update();
    }).catch(() => {});
  }

  const canvas = addCanvas();
  if (typeof Worker === 'function' && typeof canvas.transferControlToOffscreen === 'function') {
    renderer = connectWorker(canvas, () => {
      if (!onMainThread) onFirstFrame();
    }, useMainThread);
  }
  if (!renderer) useMainThread();

  const dimensions = typeof ResizeObserver === 'function' ? new ResizeObserver(update) : null;
  const intersection = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        update();
      })
    : null;
  dimensions?.observe(card);
  intersection?.observe(card);
  window.addEventListener('resize', update);
  motion.addEventListener?.('change', update);
  document.addEventListener('visibilitychange', update);
  update();

  return {
    setOptions(next) {
      options = next;
      update();
    },
    destroy() {
      stopped = true;
      clearFirstFrameTimer();
      renderer?.stop();
      dimensions?.disconnect();
      intersection?.disconnect();
      window.removeEventListener('resize', update);
      motion.removeEventListener?.('change', update);
      document.removeEventListener('visibilitychange', update);
      delete host.dataset.painted;
      host.replaceChildren();
    },
  };
}
