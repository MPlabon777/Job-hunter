'use strict';
// The content script's own flow, against a fake extension runtime: filling before the
// documents are ready, answering in the panel, and the match card.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const SRC = ['formkit.js', 'panel.js', 'content.js'].map((f) =>
  fs.readFileSync(path.join(__dirname, '..', 'src', 'content', f), 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function eventually(check, what) {
  const end = Date.now() + 8000;
  while (Date.now() < end) { if (check()) return; await sleep(20); }
  assert.fail(`never happened: ${what}`);
}

const windows = [];
test.after(() => windows.forEach((w) => w.close()));

const FORM = `<!doctype html><title>Apply</title><h1>Senior SDET</h1><form>
  <label for="first_name">First name</label><input id="first_name" name="first_name" required>
  <label for="email">Email</label><input id="email" name="email" type="email" required>
  <label for="resume">Resume</label><input id="resume" name="resume" type="file" required>
  <fieldset><legend>Do you need sponsorship?</legend>
    <label><input type="radio" name="spon" value="1" required> Yes</label>
    <label><input type="radio" name="spon" value="0"> No</label></fieldset>
  <label for="story">Describe a hard bug</label><textarea id="story" name="story" required></textarea>
  <button>Submit application</button></form>`;
const POSTING = `<!doctype html><title>Senior SDET</title><script type="application/ld+json">
  {"@type":"JobPosting","title":"Senior SDET","hiringOrganization":{"name":"Acme"}}</script>
  <h1>Senior SDET</h1><a href="/apply">Apply</a>`;

const MATCH = { score: 71, category: 'moderately_relevant', matched: ['Python'],
  missing: ['Kafka'], disqualifiers: [], warnings: [], saved: false };

/** Load the scripts into a page with a scripted service worker; returns the page and calls. */
function open(html, handlers, url = 'https://careers.acme.test/jobs/123456') {
  const dom = new JSDOM(html, { url, runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  windows.push(w);
  const calls = [];
  const all = {
    status: () => ({ signedIn: true, paused: false, settings: { autoFill: true, tailor: true,
      allowDrafts: true, generalAnswers: true, useLlm: false, recordOnSubmit: true,
      overwrite: false, matchOnJobPages: true } }),
    tabJob: () => null, tabJobSet: () => null,
    resolveJob: () => ({ job_id: 'job-1', title: 'Senior SDET' }),
    match: () => MATCH,
    download: () => ({ base64: 'aGk=', contentType: 'text/plain' }),
    ...handlers,
  };
  w.chrome = { runtime: { onMessage: { addListener() {} },
    sendMessage(msg, cb) {
      calls.push(msg);
      Promise.resolve().then(() => all[msg.type](msg)).then((data) => cb({ ok: true, data }),
        (err) => cb({ ok: false, error: { status: 400, code: 'x', message: err.message } }));
    } } };
  // jsdom has neither of these.
  w.CSS = { escape: (s) => String(s) };
  w.DataTransfer = class { constructor() { this.files = []; this.items = { add: (f) => this.files.push(f) }; } };
  Object.defineProperty(w.HTMLInputElement.prototype, 'files', {
    get() { return this.jhFiles || []; }, set(v) { this.jhFiles = v; }, configurable: true });
  for (const src of SRC) w.eval(src);
  const shadow = () => w.document.querySelector('#job-hunter-panel')?.shadowRoot;
  return { w, doc: w.document, calls, shadow,
    text: () => (shadow() ? shadow().querySelector('.box').textContent : ''),
    button: (name) => [...shadow().querySelectorAll('button')].find((b) => b.textContent.includes(name)),
    of: (type) => calls.filter((c) => c.type === type) };
}

/** A fill plan as the server makes it for FORM. */
function plan({ body }) {
  const has = (n) => body.fields.some((f) => f.name === n);
  const out = { values: [], files: [], escalations: [], notes: [], waiting: [] };
  if (has('first_name')) {
    out.values.push({ name: 'first_name', label: 'First name', value: 'Jane', source: 'profile' });
    out.escalations.push({ name: 'spon', label: 'Do you need sponsorship?', required: true,
      reason: 'Not in your answer profile yet' },
    { name: 'story', label: 'Describe a hard bug', required: true, reason: 'No confirmed answer' });
  }
  if (has('resume')) {
    if (body.documents_pending) out.waiting.push('resume');
    else {
      out.files.push({ name: 'resume', label: 'Resume', document: { filename: 'Jane.docx',
        status: 'draft', download_path: '/x' } });
    }
  }
  return out;
}

test('fills the form at once and attaches the documents when they are ready', async () => {
  let finish;
  const page = open(FORM, { fillPlan: plan,
    materials: () => new Promise((r) => { finish = r; }) });
  await eventually(() => page.doc.querySelector('#first_name').value === 'Jane', 'early fill');
  assert.equal(page.doc.querySelector('#resume').files.length, 0);
  await eventually(() => /Preparing your resume/.test(page.text()), 'says what it waits for');
  // The user can already type, and it is kept.
  page.doc.querySelector('#story').value = 'Mine';
  finish({ resume: { id: 'r1' }, cover_letter: { id: 'c1' }, problems: [] });
  await eventually(() => page.doc.querySelector('#resume').files.length === 1, 'resume attached');
  assert.equal(page.doc.querySelector('#story').value, 'Mine');
  const plans = page.of('fillPlan');
  assert.deepEqual(plans.map((c) => c.body.documents_pending), [true, false]);
  assert.deepEqual([...plans[1].body.fields.map((f) => f.name)], ['resume']);
  assert.equal(plans[1].body.resume_version_id, 'r1');
  await eventually(() => /Needs you \(2\)/.test(page.text()), 'result');
  assert.match(page.text(), /71%/);
});

test('says so when the documents cannot be made, with the rest filled', async () => {
  const page = open(FORM, { fillPlan: plan, materials: () => { throw new Error('No verified facts'); } });
  await eventually(() => /No verified facts/.test(page.text()), 'the reason');
  assert.equal(page.doc.querySelector('#first_name').value, 'Jane');
});

test('answers given in the panel go on the page and are remembered', async () => {
  const page = open(FORM, { fillPlan: plan, materials: () => ({ resume: { id: 'r1' }, problems: [] }),
    draftAnswer: () => ({ text: 'Found a race in the payment tests.' }),
    savePanelAnswers: (m) => m.answers.map((a, i) => ({ question: a.question, key: `k${i}`,
      covers: i === 0 ? 'Need sponsorship?' : null })) });
  await eventually(() => /Needs you \(2\)/.test(page.text()), 'result');
  const [spon, story] = [...page.shadow().querySelectorAll('.q select, .q textarea')];
  assert.deepEqual([...spon.options].map((o) => o.value), ['', 'Yes', 'No']);
  spon.value = 'No';
  page.button('Start from my resume').click();
  await eventually(() => story.value === 'Found a race in the payment tests.', 'draft');
  assert.equal(page.doc.querySelector('#story').value, ''); // a draft is not filled in by itself
  page.button('Fill and remember (2)').click();
  await eventually(() => /All questions answered/.test(page.text()), 'done');
  assert.equal(page.doc.querySelector('[name=spon]:checked').value, '0');
  assert.equal(page.doc.querySelector('#story').value, 'Found a race in the payment tests.');
  assert.equal(page.doc.querySelectorAll('[data-jh-needs-you]').length, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(page.of('savePanelAnswers')[0].answers[0])),
    { question: 'Do you need sponsorship?', kind: 'radio', options: ['Yes', 'No'], answer: 'No' });
});

test('questions only the user may answer have no box in the panel', async () => {
  const page = open(FORM, { materials: () => ({ resume: null, problems: [] }),
    fillPlan: (m) => ({ ...plan(m), files: [], waiting: [], escalations: [{ name: 'spon', required: true,
      label: 'Do you need sponsorship?', reason: 'Only you', always_ask: true }] }) });
  await eventually(() => /Needs you \(1\)/.test(page.text()), 'result');
  assert.equal(page.shadow().querySelectorAll('.q select, .q input').length, 0);
});

test('a posting page sends nothing until the user asks, and a skill needs a clear yes', async () => {
  const page = open(POSTING, {
    addSkill: () => ({ ...MATCH, score: 80, matched: ['Python', 'Kafka'], missing: [] }),
    saveJob: () => null });
  await eventually(() => page.shadow() && page.button('Check my match'), 'offer');
  assert.equal(page.of('resolveJob').length, 0);
  page.button('Check my match').click();
  await eventually(() => /71%/.test(page.text()), 'match card');
  page.button('+ Kafka').click();
  assert.equal(page.of('addSkill').length, 0); // asked first
  page.button('Yes, I have it').click();
  await eventually(() => /80%/.test(page.text()), 'new score');
  assert.ok(page.button('Update my resume with Kafka'));
  page.button('Save job').click();
  await eventually(() => !page.button('Save job'), 'saved');
});

test('no offer on job sites whose terms rule out extensions', async () => {
  const page = open(POSTING, {}, 'https://www.linkedin.com/jobs/view/123');
  await sleep(900);
  assert.equal(page.shadow(), undefined);
});
