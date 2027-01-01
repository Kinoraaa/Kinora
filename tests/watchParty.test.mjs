import assert from 'node:assert/strict';
import { afterEach, beforeEach, mock, test } from 'node:test';
import { createWatchParty, itemKey, otherEpisode, targetPosition } from '../src/lib/watchParty.js';

class Video extends EventTarget {
  constructor() {
    super();
    Object.assign(this, { time: 0, paused: true, ended: false, seeking: false, readyState: 4, duration: 3000, playbackRate: 1, dataset: {}, seeks: [], stuck: 0 });
  }
  get currentTime() { return this.time; }
  set currentTime(value) { this.seeks.push(value); this.time = value; this.dispatchEvent(new Event('seeked')); }
  play() { this.paused = false; this.dispatchEvent(new Event('play')); return Promise.resolve(); }
  pause() { this.paused = true; this.dispatchEvent(new Event('pause')); }
  load() { this.dispatchEvent(new Event('loadedmetadata')); }
}

let video;
let sent;
const run = seconds => {
  for (let i = 0; i < seconds * 4; i += 1) {
    if (!video.paused && video.readyState >= 3) video.time += 0.25 * video.playbackRate;
    mock.timers.tick(250);
  }
};
const party = extra => createWatchParty({ send: data => sent.push(data), getVideo: () => video, ...extra });
const state = extra => ({ host: 'ana', playing: true, position: 0, rate: 1, item: 'tv:1:1:1', updatedAt: Date.now(), serverTime: Date.now(), ...extra });
const near = (a, b, margin = 1) => assert.ok(Math.abs(a - b) <= margin, `${a} ≉ ${b}`);

beforeEach(() => {
  mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_800_000_000_000 });
  globalThis.window = globalThis;
  video = new Video();
  sent = [];
});
afterEach(() => mock.timers.reset());

test('quien manda publica play, pausa, salto y velocidad', () => {
  const host = party();
  host.setItem('tv:1:1:1');
  host.start(null, true);
  assert.deepEqual(sent, []);
  video.play();
  run(3);
  video.currentTime = 600;
  video.playbackRate = 1.5;
  video.dispatchEvent(new Event('ratechange'));
  video.pause();
  assert.deepEqual(sent.map(x => [x.action, x.rate, x.item]), [['play', 1, 'tv:1:1:1'], ['play', 1, 'tv:1:1:1'], ['play', 1.5, 'tv:1:1:1'], ['pause', 1.5, 'tv:1:1:1']]);
  assert.equal(sent[1].position, 600);
  host.stop();
});

test('recargar el video no manda a los demás al minuto 0', () => {
  const host = party();
  host.start(null, true);
  video.play();
  run(20);
  sent.length = 0;
  video.time = 0; // cambio de servidor: carga en 0 y vuelve a su minuto
  video.load();
  video.play();
  run(1);
  video.currentTime = 21;
  run(4);
  assert.ok(sent.every(x => x.position > 15), JSON.stringify(sent));
  host.stop();
});

test('si al anfitrión se le corta, la sala lo espera y sigue con él', () => {
  const host = party();
  host.start(null, true);
  video.play();
  run(5);
  sent.length = 0;
  video.readyState = 2;
  run(5);
  assert.equal(sent.at(-1).action, 'pause');
  video.readyState = 4;
  run(3);
  assert.equal(sent.at(-1).action, 'play');
  near(sent.at(-1).position, 5.5);
  host.stop();
});

test('el invitado se pone donde va la sala y corrige sin saltos la deriva pequeña', () => {
  const guest = party();
  guest.setItem('tv:1:1:1');
  guest.start(state({ position: 300 }), false);
  assert.equal(video.paused, false);
  near(video.time, 300);
  run(5);
  const seeks = video.seeks.length;
  video.time -= 1.5;
  run(40);
  assert.equal(video.seeks.length, seeks);
  near(video.time, 345, 0.5);
  assert.equal(video.playbackRate, 1);
  guest.stop();
});

test('sigue la velocidad del anfitrión sin andar saltando', () => {
  const guest = party();
  guest.start(state({ position: 100, rate: 1.5 }), false);
  run(30);
  near(video.playbackRate, 1.5, 0.1);
  near(video.time, 145, 1);
  assert.equal(video.seeks.length, 1);
  guest.stop();
});

test('en una conexión lenta el segundo salto compensa lo que tarda en cargar', () => {
  const guest = party();
  video.readyState = 4;
  guest.start(state({ position: 500 }), false);
  let loads = 0;
  for (let i = 0; i < 60; i += 1) {
    if (video.seeks.length > loads) { loads = video.seeks.length; video.readyState = 2; run(4); video.readyState = 4; }
    run(1);
  }
  assert.ok(video.seeks.length <= 3, `saltó ${video.seeks.length} veces`);
  near(video.time, targetPosition(state({ position: 500, updatedAt: 1_800_000_000_000, serverTime: 0 })), 2.5);
  guest.stop();
});

test('sin sincronizar nadie mueve su video; al volver alcanza a la sala', () => {
  const guest = party();
  guest.start(state({ position: 300 }), false);
  guest.setFollow(false);
  video.pause();
  video.time = 50;
  guest.apply(state({ position: 900 }));
  run(10);
  assert.deepEqual([video.paused, video.time], [true, 50]);
  guest.setFollow(true);
  assert.equal(video.paused, false);
  near(video.time, 910);
  guest.stop();
});

test('el cambio de capítulo lleva a los invitados y no toca el capítulo anterior', () => {
  const going = [];
  const guest = party({ onEpisode: next => going.push(next) });
  guest.setItem('tv:1:1:1');
  guest.start(state({ position: 1200 }), false);
  guest.apply(state({ playing: false, position: 0, item: 'tv:1:1:2' }));
  assert.deepEqual(going, [{ season: 1, episode: 2 }]);
  near(video.time, 1200);
  guest.setItem('tv:1:1:2');
  run(2);
  near(video.time, 1202, 1); // aún es el video de antes
  video.time = 0;
  video.load();
  run(1);
  assert.equal(video.paused, true);
  guest.apply(state({ position: 3, item: 'tv:1:1:2' }));
  assert.equal(going.length, 1);
  assert.equal(video.paused, false);
  guest.stop();
});

test('al cambiar de capítulo el anfitrión avisa en pausa y espera a que cargue', () => {
  const host = party();
  host.setItem('tv:1:1:1');
  host.start(null, true);
  video.play();
  run(5);
  sent.length = 0;
  host.setItem('');
  host.setItem('tv:1:2:1');
  run(10);
  assert.deepEqual(sent.map(x => [x.action, x.position, x.item]), [['pause', 0, 'tv:1:2:1']]);
  video.time = 0;
  video.load();
  run(4);
  assert.deepEqual([sent.at(-1).action, sent.at(-1).item], ['play', 'tv:1:2:1']);
  host.stop();
});

test('claves de lo que se ve', () => {
  assert.equal(itemKey({ id: 615, media: 'tv', season: 1, episode: 5 }), 'tv:615:1:5');
  assert.equal(itemKey({ id: '27205', media: 'movie' }), 'movie:27205');
  assert.equal(itemKey({ id: 615, media: 'tv', season: 1 }), '');
  assert.equal(otherEpisode('tv:9:1:2', 'tv:1:1:1'), null);
  assert.equal(otherEpisode('movie:1', 'movie:2'), null);
});
