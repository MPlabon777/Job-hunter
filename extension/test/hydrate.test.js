'use strict';
// Pages that hydrate late (server-rendered React, as on Greenhouse's newer boards) swap the
// form for an empty copy after it first appears. Uses the mock ATS "hydrate" page, whose
// script runs here as it does in the browser.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const kit = require('../src/content/formkit.js');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const windows = [];
test.after(() => windows.forEach((w) => w.close()));

function load(hydrateMs = 80) {
  const html = fs.readFileSync(path.join(__dirname, 'fixtures', 'mock-ats-hydrate.html'), 'utf8');
  const dom = new JSDOM(html, {
    url: `http://localhost:8100/acme-robotics/jobs/hydrate-7?hydrate_ms=${hydrateMs}`,
    runScripts: 'dangerously', pretendToBeVisual: true });
  windows.push(dom.window);
  return dom.window.document;
}

const VALUES = [
  { name: 'first_name', label: 'First name', value: 'Jane' },
  { name: 'email', label: 'Email', value: 'jane@example.com' },
  { name: 'q_work_auth', label: 'Work authorization', value: 'Yes' },
  { name: 'q_sponsorship', label: 'Sponsorship', value: 'No' },
  { name: 'consent_future', label: 'Consent', value: 'yes' },
];
// jsdom has no DataTransfer, so stand in for an attached file the way attachFile leaves it.
function giveFile(doc) {
  Object.defineProperty(doc.querySelector('[name="resume"]'), 'files',
    { value: [{ name: 'resume.docx' }], configurable: true });
}

const formOf = (doc) => kit.findApplicationForm(doc);
const val = (doc, name) => doc.querySelector(`[name="${name}"]`).value;

test('a fill made before hydration is wiped, along with anything the extension inserted', async () => {
  const doc = load(80);
  const form = formOf(doc);
  kit.extractFields(form);
  await kit.applyAll(form, VALUES, {});
  giveFile(doc);
  const panel = doc.createElement('div');
  panel.id = 'job-hunter-panel';
  doc.documentElement.append(panel);
  assert.equal(val(doc, 'first_name'), 'Jane');

  await sleep(200);
  assert.equal(doc.body.getAttribute('data-hydrated'), '1');
  assert.equal(val(doc, 'first_name'), '');
  assert.equal(doc.querySelector('[name="consent_future"]').checked, false);
  assert.equal(doc.getElementById('job-hunter-panel'), null);
  assert.equal(form.isConnected, false);
});

test('waitForSettle waits for load and for the page to stop changing', async () => {
  const doc = load(150);
  const r = await kit.waitForSettle(doc, { quietMs: 250, maxMs: 3000 });
  assert.equal(r.settled, true);
  // It did not settle in the quiet gap before hydration: the swap restarted the clock.
  assert.equal(doc.body.getAttribute('data-hydrated'), '1');
  assert.ok(r.waitedMs >= 150, `waited ${r.waitedMs} ms`);
});

test('waitForSettle gives up after maxMs on a page that never stops changing', async () => {
  const doc = load(100000);
  const timer = setInterval(() => doc.body.append(doc.createElement('span')), 20);
  try {
    const r = await kit.waitForSettle(doc, { quietMs: 100, maxMs: 300 });
    assert.equal(r.settled, false);
  } finally {
    clearInterval(timer);
  }
});

test('waitForSettle ignores changes the caller says are its own', async () => {
  const doc = load(100000);
  const timer = setInterval(() => {
    const p = doc.createElement('div');
    p.id = 'job-hunter-panel';
    doc.documentElement.append(p);
  }, 20);
  try {
    const r = await kit.waitForSettle(doc, { quietMs: 100, maxMs: 2000,
      ignore: (rec) => [...rec.addedNodes].every((n) => n.id === 'job-hunter-panel') });
    assert.equal(r.settled, true);
  } finally {
    clearInterval(timer);
  }
});

test('after hydration, cleared answers and files are found and filled again', async () => {
  const doc = load(80);
  let form = formOf(doc);
  kit.extractFields(form);
  await kit.applyAll(form, VALUES, {});
  giveFile(doc);
  assert.deepEqual(kit.clearedValues(form, VALUES), []);
  assert.equal(kit.fileCleared(form, 'resume'), false);

  await sleep(200);
  form = formOf(doc);
  kit.extractFields(form); // the fresh fields carry no tags until read again
  const lost = kit.clearedValues(form, VALUES);
  assert.deepEqual(lost.map((v) => v.name).sort(),
    ['consent_future', 'email', 'first_name', 'q_sponsorship', 'q_work_auth']);
  assert.equal(kit.fileCleared(form, 'resume'), true);

  const report = await kit.applyAll(form, lost, { overwrite: false });
  assert.ok(report.every((r) => r.result === 'filled'), JSON.stringify(report));
  assert.equal(val(doc, 'first_name'), 'Jane');
  assert.equal(val(doc, 'q_work_auth'), 'Yes');
  assert.equal(doc.querySelector('[name="q_sponsorship"][value="No"]').checked, true);
  assert.equal(doc.querySelector('[name="consent_future"]').checked, true);
  assert.deepEqual(kit.clearedValues(form, VALUES), []);
});

test('answers the user changed or touched are never treated as cleared', async () => {
  const doc = load(100000);
  const form = formOf(doc);
  kit.extractFields(form);
  await kit.applyAll(form, VALUES, {});
  // The user rewrote one answer and emptied another on purpose.
  doc.querySelector('[name="first_name"]').value = 'Janet';
  doc.querySelector('[name="email"]').value = '';
  const lost = kit.clearedValues(form, VALUES, new Set(['email']));
  assert.deepEqual(lost, []);
});
