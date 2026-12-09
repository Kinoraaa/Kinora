const TAU = Math.PI * 2;
const WIDTH = 92;
const HEIGHT = 104;

const blobs = [
  { phase: .21, duration: 26, lane: .23, width: .44, height: .31, angle: -.50, curve: .28, tail: .16, heat: 1.05 },
  { phase: .34, duration: 24, lane: .71, width: .43, height: .30, angle: 1.08, curve: -.19, tail: -.15, heat: .97 },
  { phase: .47, duration: 25, lane: .39, width: .49, height: .36, angle: -.37, curve: .49, tail: .22, heat: 1.12 },
  { phase: .60, duration: 23, lane: .66, width: .44, height: .31, angle: .68, curve: -.38, tail: -.14, heat: 1.02 },
  { phase: .72, duration: 27, lane: .29, width: .36, height: .25, angle: -.93, curve: .18, tail: .12, heat: .92 },
  { phase: .86, duration: 24, lane: .68, width: .32, height: .23, angle: .34, curve: -.30, tail: -.16, heat: .90 },
];

const pockets = [
  { host: 0, phase: .2, width: .17, height: .10, angle: -.85, curve: .25, offset: .63 },
  { host: 1, phase: 2.8, width: .22, height: .11, angle: 1.18, curve: -.29, offset: -.56 },
  { host: 2, phase: .9, width: .35, height: .15, angle: .08, curve: .58, offset: .73 },
  { host: 3, phase: 1.4, width: .27, height: .13, angle: -.59, curve: -.38, offset: -.69 },
];

export const clamp = value => Math.max(0, Math.min(1, value));

export function smooth(low, high, value) {
  const run = clamp((value - low) / (high - low));
  return run * run * (3 - 2 * run);
}

export function createField() {
  const values = new Float32Array(WIDTH * HEIGHT);
  const cooling = new Float32Array(values.length);
  const bodies = blobs.map(() => ({}));

  function moveBody(body, blob, time) {
    const travel = (time / blob.duration + blob.phase) % 1;
    const phase = time * (9 / blob.duration) + blob.phase * TAU;
    const stretch = 1 + .20 * Math.sin(phase * 1.23 + blob.angle);
    body.phase = phase;
    body.x = blob.lane + .10 * Math.sin(phase) + .05 * Math.sin(phase * 1.71 + blob.angle);
    body.y = 1.22 - 1.44 * travel + .046 * Math.cos(phase * 1.17);
    body.width = blob.width * stretch;
    body.height = blob.height / stretch;
    body.angle = blob.angle + .51 * Math.sin(phase * 1.05);
    body.curve = blob.curve + .26 * Math.sin(phase * 1.39 + .8);
    body.tail = blob.tail * (1 + .29 * Math.sin(phase * 1.54));
    body.fade = smooth(.01, .15, travel) * (1 - smooth(.85, .995, travel));
    body.heat = blob.heat * body.fade;
    body.pullX = 0;
    body.pullY = 0;
  }

  function deposit(x, y, width, height, angle, curve, amount, target = values) {
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    const bentHeight = height * (1 + Math.abs(curve));
    const spanX = Math.abs(cos) * width + Math.abs(sin) * bentHeight;
    const spanY = Math.abs(sin) * width + Math.abs(cos) * bentHeight;
    const left = Math.max(0, Math.floor((x - spanX) * (WIDTH - 1)));
    const right = Math.min(WIDTH - 1, Math.ceil((x + spanX) * (WIDTH - 1)));
    const top = Math.max(0, Math.floor((y - spanY) * (HEIGHT - 1)));
    const bottom = Math.min(HEIGHT - 1, Math.ceil((y + spanY) * (HEIGHT - 1)));
    const stepAlong = cos / (width * (WIDTH - 1));
    const stepAcross = -sin / (height * (WIDTH - 1));
    const dx = left / (WIDTH - 1) - x;

    for (let row = top; row <= bottom; row++) {
      const dy = row / (HEIGHT - 1) - y;
      let along = (dx * cos + dy * sin) / width;
      let across = (dy * cos - dx * sin) / height;
      for (let col = left, index = row * WIDTH + left; col <= right; col++, index++) {
        const alongSquared = along * along;
        const bent = across - curve * alongSquared;
        const inside = 1 - alongSquared - bent * bent;
        if (inside > 0) target[index] += amount * inside * inside * inside;
        along += stepAlong;
        across += stepAcross;
      }
    }
  }

  function connect(a, b) {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const distance = Math.hypot(dx, dy);
    const contact = (1 - smooth(.18, .50, distance)) * a.fade * b.fade;
    if (contact < .002) return;

    // The bridge narrows as contact is lost, pulling the two silhouettes toward each other.
    const pull = .23 * contact;
    a.pullX += dx * pull;
    a.pullY += dy * pull;
    b.pullX -= dx * pull;
    b.pullY -= dy * pull;
    deposit((a.x + b.x) / 2, (a.y + b.y) / 2, .08 + distance * .65,
      .055 + .085 * contact, Math.atan2(dy, dx), (a.curve - b.curve) * .26, .51 * contact);
  }

  function addBody(body) {
    const { x, y, width, height, angle, curve, heat, tail, pullX, pullY, phase } = body;
    if (heat < .001) return;
    deposit(x + pullX, y + pullY, width, height, angle, curve, heat);

    // A displaced lobe travels with each body and can remain as a smaller drop when its neck thins.
    const drift = Math.sin(phase * 1.37 + angle);
    const tailX = x + Math.cos(angle) * tail + pullX * .35;
    const tailY = y + .13 + Math.sin(angle) * tail + .052 * drift + pullY * .35;
    deposit(tailX, tailY, width * (.53 + .08 * drift), height * .60, angle - .85 * drift,
      -curve * .64, heat * (.36 + .13 * drift));
  }

  function sample(x, y) {
    const px = clamp(x) * (WIDTH - 1);
    const py = clamp(y) * (HEIGHT - 1);
    const left = Math.floor(px);
    const top = Math.floor(py);
    const right = Math.min(WIDTH - 1, left + 1);
    const bottom = Math.min(HEIGHT - 1, top + 1);
    const across = px - left;
    const down = py - top;
    const a = values[top * WIDTH + left] * (1 - across) + values[top * WIDTH + right] * across;
    const b = values[bottom * WIDTH + left] * (1 - across) + values[bottom * WIDTH + right] * across;
    return a + (b - a) * down;
  }

  function carvePockets() {
    cooling.fill(0);
    for (const pocket of pockets) {
      const host = bodies[pocket.host];
      const phase = host.phase * 1.13 + pocket.phase;
      const opening = smooth(.04, .90, .5 + .5 * Math.sin(phase));
      const x = host.x + host.pullX * 1.25 + .10 * Math.sin(phase * .79 + pocket.angle);
      const y = host.y + host.pullY * 1.25 + .068 * Math.cos(phase * 1.16);
      const strength = host.fade * opening * smooth(.15, .56, sample(x, y));
      if (strength <= .001) continue;

      const size = .50 + .50 * opening;
      const width = pocket.width * size;
      const height = pocket.height * size;
      const angle = pocket.angle + .52 * Math.sin(phase * .9);
      const curve = pocket.curve + .23 * Math.cos(phase);
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      deposit(x, y, width * .88, height, angle, curve, strength * 1.02, cooling);

      // The offset lobes swell independently, shifting the outline and its indentations.
      const drift = Math.sin(phase * 1.43 + pocket.angle);
      const reach = width * (.49 + .14 * drift);
      const offset = height * (pocket.offset + .30 * Math.cos(phase * 1.62));
      deposit(x + reach * cos - offset * sin, y + reach * sin + offset * cos,
        width * .61, height * (.65 + .12 * drift), angle + .79 * drift, -curve,
        strength * (.78 + .16 * drift), cooling);

      const wake = Math.cos(phase * 1.07 + pocket.phase);
      const back = width * (.44 + .13 * wake);
      const cross = height * (-pocket.offset * .56 + .28 * wake);
      deposit(x - back * cos - cross * sin, y - back * sin + cross * cos,
        width * .52, height * .72, angle - .64 * wake, curve * .45,
        strength * (.52 + .19 * wake), cooling);
    }
  }

  return {
    update(time) {
      values.fill(0);
      bodies.forEach((body, index) => moveBody(body, blobs[index], time));
      for (let index = 0; index < bodies.length; index++) {
        for (let other = index + 1; other < bodies.length; other++) connect(bodies[index], bodies[other]);
      }
      for (const body of bodies) addBody(body);
      carvePockets();

      for (let index = 0; index < values.length; index++) {
        // Cooling tapers the heat through the whole rim of the pocket.
        const transmission = 1 - clamp(cooling[index]);
        const heat = .053 + values[index] * .86 * transmission * transmission;
        const excess = Math.max(0, heat - .72);
        values[index] = Math.min(heat, .72) + .28 * excess / (.28 + excess);
      }
    },
    sample,
  };
}
