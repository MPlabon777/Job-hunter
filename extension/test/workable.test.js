'use strict';
// Markup from a real Workable form (mock ATS /workable/...): an icon-only drop zone label
// whose <svg> carries fallback text, and yes/no questions as role=radiogroup fieldsets with
// no <legend>, named by aria-labelledby, with div[role=radio] options.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const kit = require('../src/content/formkit.js');

const windows = [];
test.after(() => windows.forEach((w) => w.close()));

function load() {
  const html = fs.readFileSync(path.join(__dirname, 'fixtures', 'workable.html'), 'utf8');
  const dom = new JSDOM(html, { url: 'https://apply.workable.com/skylight-frame/j/658F999AE7/apply/',
    runScripts: 'dangerously', pretendToBeVisual: true });
  windows.push(dom.window);
  return dom.window.document;
}

test('the resume input is labelled by what a person sees, not an icon\'s fallback text', () => {
  const doc = load();
  const fields = kit.extractFields(kit.findApplicationForm(doc));
  const resume = fields.find((f) => f.kind === 'file');
  assert.match(resume.label, /^Resume\b/);
  assert.doesNotMatch(resume.label, /SVG/);
  assert.equal(resume.required, true);
});

test('yes/no questions read their question from aria-labelledby and options from the radios', () => {
  const doc = load();
  const fields = kit.extractFields(kit.findApplicationForm(doc));
  const q = fields.find((f) => f.name === 'QA_12768168');
  assert.deepEqual(q, { name: 'QA_12768168', kind: 'radio', required: true,
    label: 'Are you legally authorized to work in the United States without sponsorship?',
    options: ['YES', 'NO'], accept: null });
});

test('choosing an option ticks the radio and the page shows it chosen', () => {
  const doc = load();
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  const report = kit.applyValues(form, [
    { name: 'QA_12768168', label: 'Authorized', value: 'YES' },
    { name: 'QA_12768169', label: 'Sponsorship', value: 'NO' }]);
  assert.deepEqual(report.map((r) => r.result), ['filled', 'filled']);
  assert.equal(doc.querySelector('input[name=QA_12768168][value=true]').checked, true);
  assert.equal(doc.querySelector('input[name=QA_12768169][value=false]').checked, true);
  assert.equal(doc.querySelector('[data-ui=option-true] input[name=QA_12768168]')
    .closest('[role=radio]').getAttribute('aria-checked'), 'true');
});

test('a file input is recognised by its name or data-ui when its label says nothing', () => {
  const dom = new JSDOM(`<form><label for="f"><svg><text>icon</text></svg></label>
    <input type="file" id="f" data-ui="cv-upload"><input type="file" id="p" name="photo"
    accept="image/*"></form>`, { url: 'https://example.com/apply' });
  windows.push(dom.window);
  const fields = kit.extractFields(dom.window.document.querySelector('form'));
  assert.equal(fields.find((f) => f.name === 'f').label, 'Resume');
  assert.notEqual(fields.find((f) => f.name === 'photo').label, 'Resume');
});

test('the company comes from a tab title that names the job first', () => {
  const job = kit.readJob(load(), 'http://localhost:8100/workable/skylight-frame/j/W1/apply/');
  assert.equal(job.title, 'Senior QA Engineer');
  assert.equal(job.company, 'Skylight Frame');
});
