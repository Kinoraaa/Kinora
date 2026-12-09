import { createFlameRenderer } from './canvas2d.js';

let renderer;
self.addEventListener('message', ({ data }) => {
  renderer ??= createFlameRenderer(data.canvas, () => self.postMessage('painted'));
  renderer.update(data.state);
});
