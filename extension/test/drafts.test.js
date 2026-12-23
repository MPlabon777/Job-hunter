'use strict';
// Drafted written answers are outlined until the user edits them, and a site's refusal
// ("use a different browser") is recognised so it is never recorded as applied.
const test = require('node:test');
const assert = require('node:assert/strict');
const { JSDOM } = require('jsdom');
const kit = require('../src/content/formkit.js');

test('drafted answers are outlined, and the outline goes when the user edits them', () => {
  const dom = new JSDOM('<form><label for="q">Tell us about a time you improved a test framework.' +
    '</label><textarea id="q" name="q"></textarea></form>', { url: 'https://example.com/apply' });
  const doc = dom.window.document;
  const form = doc.querySelector('form');
  kit.extractFields(form);
  kit.applyValues(form, [{ name: 'q', label: 'q', value: 'A relevant example from my work.' }]);
  assert.deepEqual(kit.markDraft(form, ['q', 'missing']), ['q']);
  const box = doc.getElementById('q');
  assert.equal(box.getAttribute('data-jh-draft'), '1');
  assert.match(box.getAttribute('title'), /draft/i);
  // The extension's own events do not count as the user editing it.
  box.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  assert.equal(box.getAttribute('data-jh-draft'), '1');
  dom.window.close();
});

test('a refusal to process the application is recognised and quoted', () => {
  assert.equal(kit.refusalIn("Oops! We couldn't process your request. Please access the " +
    'application from a different browser and try again.'),
  "We couldn't process your request. Please access the application from a different browser " +
    'and try again.');
  assert.ok(kit.refusalIn('Unusual traffic from your network. Please verify you are human.'));
  for (const fine of ['Thank you for applying!', 'You will test across different browsers.',
    'We test in another browser too.', 'Your application was received.']) {
    assert.equal(kit.refusalIn(fine), '', fine);
  }
});
