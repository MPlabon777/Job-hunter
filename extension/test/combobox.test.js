'use strict';
// Custom dropdowns like Greenhouse's react-select questions, using the mock ATS "remix" page,
// whose widget script runs here as it does in the browser.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const kit = require('../src/content/formkit.js');

function load() {
  const html = fs.readFileSync(path.join(__dirname, 'fixtures', 'mock-ats-remix.html'), 'utf8');
  const dom = new JSDOM(html, { url: 'http://localhost:8100/acme-robotics/jobs/remix-7',
    runScripts: 'dangerously', pretendToBeVisual: true });
  return dom.window.document;
}

test('custom dropdowns are read as selects, with options read by opening them', async () => {
  const doc = load();
  const form = kit.findApplicationForm(doc);
  const fields = await kit.readComboOptions(kit.extractFields(form), form);
  const byName = Object.fromEntries(fields.map((f) => [f.name, f]));
  assert.deepEqual(byName.q_work_auth, {
    name: 'q_work_auth', label: 'Are you legally authorized to work in the United States?',
    kind: 'select', required: true, options: ['Yes', 'No'], accept: null });
  assert.deepEqual(byName.eeo_gender.options, ['Male', 'Female', 'Non-binary',
    "I don't wish to answer"]);
  // The hidden inputs that carry the values are not fields of their own.
  assert.equal(fields.filter((f) => f.name === 'q_work_auth').length, 1);
  // Every menu was closed again.
  assert.equal(doc.querySelectorAll('.select__menu').length, 0);
});

test('fills custom dropdowns by clicking the matching option, and checks it took', async () => {
  const doc = load();
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  const report = await kit.applyAll(form, [
    { name: 'first_name', label: 'First name', value: 'Jane' },
    { name: 'q_work_auth', label: 'Work authorization', value: 'yes' },
    { name: 'eeo_veteran', label: 'Veteran', value: 'I am not a protected veteran' },
    { name: 'eeo_gender', label: 'Gender', value: 'Robot' },
  ]);
  assert.deepEqual(Object.fromEntries(report.map((r) => [r.name, r.result])), {
    first_name: 'filled', q_work_auth: 'filled', eeo_veteran: 'filled', eeo_gender: 'no_option' });
  const hidden = (n) => doc.querySelector(`input[type=hidden][name=${n}]`).value;
  assert.equal(hidden('q_work_auth'), 'Yes');
  assert.equal(hidden('eeo_veteran'), 'I am not a protected veteran');
  assert.equal(hidden('eeo_gender'), '');
  assert.equal(doc.querySelector('#q_work_auth').closest('[data-options]')
    .querySelector('.select__single-value').textContent, 'Yes');
  assert.equal(doc.querySelectorAll('.select__menu').length, 0);

  // A second pass keeps what is already chosen.
  const again = await kit.applyAll(form, [{ name: 'q_work_auth', label: 'x', value: 'No' }]);
  assert.equal(again[0].result, 'kept');
  assert.equal(hidden('q_work_auth'), 'Yes');
});

test('custom dropdowns that need the user are outlined on their visible control', () => {
  const doc = load();
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  kit.markForUser(form, [{ name: 'q_work_auth', reason: 'x' }]);
  assert.equal(doc.querySelector('.select__control').getAttribute('data-jh-needs-you'), '1');
});

test('options come from the opened dropdown, not the phone field\'s country list', async () => {
  const doc = load();
  // As on Greenhouse: ~240 country entries are [role=option] elements on the page all along,
  // the form sits in one page-wide "container", and the input names no listbox.
  assert.ok(doc.querySelectorAll('.iti__country[role=option]').length > 20);
  assert.equal(doc.querySelector('#q_work_auth').getAttribute('aria-controls'), null);
  const form = kit.findApplicationForm(doc);
  const fields = await kit.readComboOptions(kit.extractFields(form), form);
  const byName = Object.fromEntries(fields.map((f) => [f.name, f]));
  assert.deepEqual(byName.q_work_auth.options, ['Yes', 'No']);
  assert.ok(fields.every((f) => !f.options.some((o) => /\+\d+$/.test(o))),
    'no country entries in any options');
  const report = await kit.applyAll(form, [
    { name: 'q_work_auth', label: 'Work authorization', value: 'Yes' }]);
  assert.equal(report[0].result, 'filled');
});

test('a sensitive answer is never matched to a finer choice', async () => {
  const doc = load();
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  const report = await kit.applyAll(form, [
    { name: 'eeo_race', label: 'Race/Ethnicity', value: 'Asian', sensitive: true },
    { name: 'eeo_gender', label: 'Gender', value: 'Male', sensitive: true },
  ]);
  assert.deepEqual(Object.fromEntries(report.map((r) => [r.name, r.result])),
    { eeo_race: 'no_option', eeo_gender: 'filled' });
  assert.equal(doc.querySelector('input[type=hidden][name=eeo_race]').value, '');
  // Even when not marked sensitive, a value only contained in options is not guessed.
  const loose = await kit.applyAll(form, [
    { name: 'eeo_race', label: 'Race/Ethnicity', value: 'Asian' }]);
  assert.equal(loose[0].result, 'no_option');
});
