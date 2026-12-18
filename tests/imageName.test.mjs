import assert from 'node:assert/strict';
import test from 'node:test';
import { isSafeImageName } from '../src/lib/imageName.js';

test('the first extension decides: a script disguised as an image is rejected', () => {
  for (const name of ['imagen.php.jpg', 'imagen.php.png', 'foto.PHTML.webp', 'x.svg.png', 'a.html.jpeg', 'shell.jsp.jpg']) {
    assert.equal(isSafeImageName(name), false, name);
  }
});

test('ordinary photo names pass, including dotted timestamps', () => {
  for (const name of ['foto.jpg', 'IMG_2041.JPEG', 'avatar.webp', 'Captura de pantalla 2026-12-18 a las 10.30.15.png', 'image']) {
    assert.equal(isSafeImageName(name), true, name);
  }
});

test('non-image extensions are rejected even alone', () => {
  for (const name of ['imagen.php', 'foto.svg', 'foto.gif.exe']) assert.equal(isSafeImageName(name), false, name);
});
