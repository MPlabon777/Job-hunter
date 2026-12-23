'use strict';
// Application forms on sites the extension knows nothing about: a company career site with
// a multi-step application (mock ATS /careers/...), and pages that must never be filled.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const kit = require('../src/content/formkit.js');

const windows = [];
test.after(() => windows.forEach((w) => w.close()));
const BASE = 'http://careers.northwind.test/careers/positions/sdet-48213';

function page(html, url, scripts = false) {
  const dom = new JSDOM(html, { url, pretendToBeVisual: true,
    runScripts: scripts ? 'dangerously' : undefined });
  windows.push(dom.window);
  return dom.window.document;
}
const fixture = (name, url, scripts) => page(
  fs.readFileSync(path.join(__dirname, 'fixtures', name), 'utf8'), url, scripts);

test('finds an application built without a <form>, and not the site search box', () => {
  const doc = fixture('careers-step1.html', BASE);
  const form = kit.findApplicationForm(doc);
  assert.ok(form, 'application found');
  assert.equal(form.id, 'apply');
  const names = kit.extractFields(form).map((f) => [f.label, f.kind]);
  assert.deepEqual(names, [['Full name', 'text'], ['E-mail address', 'email'],
    ['Mobile phone', 'tel'], ['Upload your CV', 'file']]);
});

test('the questions step that replaces it on the same address is found too', () => {
  const doc = fixture('careers-step1.html', BASE, true);
  doc.getElementById('next').click();
  assert.equal(doc.body.getAttribute('data-step'), '2');
  const form = kit.findApplicationForm(doc);
  assert.ok(form, 'questions step found without any earlier context');
  const fields = kit.extractFields(form);
  assert.deepEqual(fields.map((f) => f.kind).sort(), ['radio', 'select', 'text', 'textarea']);
});

test('a final page with only self-identification counts only as a later step', () => {
  const doc = fixture('careers-review.html', `${BASE}/review`);
  assert.equal(kit.findApplicationForm(doc), null);
  const form = kit.findApplicationForm(doc, { continuing: true });
  assert.equal(form && form.id, 'final');
});

test('never mistakes search filters, newsletters or sign-ins for an application', () => {
  const filters = page(`<h1>Open jobs</h1><form id="f">
    <label for="d">Department</label><select id="d"><option>All</option><option>QA</option></select>
    <label for="l">Location</label><select id="l"><option>All</option></select>
    <label for="t">Type</label><select id="t"><option>All</option></select>
    <label for="k">Keywords</label><input id="k" type="text"><button>Search</button></form>`,
  'https://example.com/careers/jobs');
  assert.equal(kit.findApplicationForm(filters), null);

  const news = page(`<h1>Careers</h1><form><label for="e">Email</label><input id="e"
    type="email" required><label for="n">Name</label><input id="n" name="name">
    <button>Subscribe to job alerts</button></form>`, 'https://example.com/careers');
  assert.equal(kit.findApplicationForm(news), null);

  const signin = page(`<h1>Apply</h1><form><label for="e">Email</label><input id="e" type="email">
    <label for="f">First name</label><input id="f"><label for="l">Last name</label><input id="l">
    <label for="p">Password</label><input id="p" type="password"></form>`,
  'https://example.com/apply');
  assert.equal(kit.findApplicationForm(signin), null);

  const contact = page(`<h1>Contact us</h1><form><label for="n">Name</label><input id="n">
    <label for="e">Email</label><input id="e" type="email"><label for="m">Message</label>
    <textarea id="m"></textarea></form>`, 'https://shop.example.com/contact');
  assert.equal(kit.findApplicationForm(contact), null);
});

test('job ids are read from common addresses, to tell steps from other jobs', () => {
  assert.equal(kit.jobRefOf('https://boards.greenhouse.io/acme/jobs/4242?gh_src=x'), 'path:4242');
  assert.equal(kit.jobRefOf('https://acme.com/careers?gh_jid=4242'), 'gh_jid:4242');
  assert.equal(kit.jobRefOf('https://jobs.lever.co/acme/0c6f1b2e-1a2b-4c3d-9e8f-0123456789ab/apply'),
    'uuid:0c6f1b2e-1a2b-4c3d-9e8f-0123456789ab');
  assert.equal(kit.jobRefOf('https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Austin-TX/Senior-SDET_R-10432/apply'),
    'req:R-10432');
  assert.equal(kit.jobRefOf(`${BASE}/review`), kit.jobRefOf(BASE));
  assert.notEqual(kit.jobRefOf(BASE), kit.jobRefOf(BASE.replace('48213', '50000')));
  assert.equal(kit.jobRefOf('https://example.com/careers'), null);
});

test('the job and company are read from a career site with no structured data', () => {
  const job = kit.readJob(fixture('careers-step1.html', BASE));
  assert.equal(job.title, 'Senior SDET');
  assert.equal(job.company, 'Northwind');
  assert.equal(kit.readJob(page('<title>Jobs</title>', 'https://jobs.acme.co.uk/x')).company, 'Acme');
  assert.equal(kit.readJob(page('<title>Jobs</title>', 'http://localhost:8100/x')).company, null);
});
