import test from 'node:test';
import assert from 'node:assert/strict';
import { isCrawler } from '../src/lib/crawler.js';
import { embeddedTitle } from '../src/lib/pageTitle.js';

const page = textContent => ({ getElementById: () => (textContent == null ? null : { textContent }) });

test('la ficha escrita en el HTML solo vale para su propia dirección', () => {
  const doc = page('{"slug":"duna","id":7,"media":"movie","title":"Duna"}');
  assert.deepEqual(embeddedTitle('duna', doc), { id: 7, media: 'movie', title: 'Duna' });
  assert.equal(embeddedTitle('otra', doc), null);
  assert.equal(embeddedTitle('duna', page(null)), null);
  assert.equal(embeddedTitle('duna', page('{roto')), null);
});

test('buscadores', () => {
  assert.equal(isCrawler('Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)'), true);
  assert.equal(isCrawler('Mozilla/5.0 (compatible; Google-InspectionTool/1.0;)'), true);
  assert.equal(isCrawler('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/159.0.0.0 Safari/537.36'), false);
});
