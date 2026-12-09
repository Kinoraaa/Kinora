const TAU = Math.PI * 2;

export function createCanvasRenderer(canvas) {
  const ctx = canvas.getContext('2d', { alpha: false });
  if (!ctx) return null;

  return {
    resize(width, height) {
      canvas.width = width;
      canvas.height = height;
    },
    clear() {
      ctx.fillStyle = '#000026';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    },
    paint(marks) {
      const { width, height } = canvas;
      for (const [u, v, seed, tint] of marks) {
        const x = u * width;
        const y = (1 - v) * height;
        const radius = Math.min(width, height) / (4 + 18 * seed);
        const petals = 5 + Math.floor(seed * 4);
        const hue = 284 + 68 * tint;
        const color = ctx.createRadialGradient(x, y, 0, x, y, radius * 1.47);
        color.addColorStop(0, '#4d123c');
        color.addColorStop(.18, `hsl(${(hue + 57) % 360}, 96%, 73%)`);
        color.addColorStop(.59, `hsl(${hue}, 86%, 53%)`);
        color.addColorStop(1, `hsla(${hue}, 84%, 45%, 0)`);

        ctx.beginPath();
        for (let step = 0; step <= 96; step++) {
          const angle = step / 96 * TAU;
          const petal = .32 + Math.abs(Math.sin(angle * petals / 2)) * 1.15;
          const edge = radius * (petal + .04 * Math.sin(13 * angle + tint * 8));
          const px = x + Math.cos(angle) * edge;
          const py = y + Math.sin(angle) * edge;
          if (step === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.closePath();
        ctx.fillStyle = color;
        ctx.fill();
      }
    },
    destroy() {},
  };
}
