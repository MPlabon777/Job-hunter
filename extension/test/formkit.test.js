'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const kit = require('../src/content/formkit.js');

function load(name, url = 'http://localhost:8100/acme-robotics/jobs/custom-123') {
  const html = fs.readFileSync(path.join(__dirname, 'fixtures', name), 'utf8');
  const dom = new JSDOM(html, { url });
  return dom.window.document;
}

test('finds the mock ATS application form and reads every visible control', () => {
  const doc = load('mock-ats-form.html');
  const form = kit.findApplicationForm(doc);
  assert.equal(form.id, 'application-form');
  const fields = kit.extractFields(form);
  const byName = Object.fromEntries(fields.map((f) => [f.name, f]));
  assert.deepEqual(byName.first_name, { name: 'first_name', label: 'First name', kind: 'text',
    required: true, options: [], accept: null });
  assert.equal(byName.resume.kind, 'file');
  assert.equal(byName.resume.accept, '.pdf,.docx');
  assert.deepEqual(byName.q_work_auth.options, ['Yes', 'No']);
  assert.equal(byName.q_sponsorship.kind, 'radio');
  assert.match(byName.q_sponsorship.label, /sponsorship/);
  assert.deepEqual(byName.q_sponsorship.options, ['Yes', 'No']);
  assert.equal(byName.q_custom.required, true);
  // The submit button is never reported as a field.
  assert.ok(!fields.some((f) => /submit/i.test(f.name)));
});

test('hidden CAPTCHA tokens are never reported, and the CAPTCHA is detected', () => {
  const doc = load('mock-ats-captcha.html');
  const fields = kit.extractFields(kit.findApplicationForm(doc));
  assert.ok(!fields.some((f) => f.name === 'g-recaptcha-response'));
  assert.equal(kit.hasCaptcha(doc), true);
  assert.equal(kit.hasCaptcha(load('mock-ats-form.html')), false);
});

test('reads Lever-style labels from the question container', () => {
  const doc = load('lever-like.html', 'https://jobs.lever.co/acme-robotics/123/apply');
  const form = kit.findApplicationForm(doc);
  assert.ok(form);
  const fields = kit.extractFields(form);
  const labels = Object.fromEntries(fields.map((f) => [f.name, f.label]));
  assert.equal(labels.name, 'Full name'); // the required marker is dropped
  assert.equal(labels.org, 'Current company');
  assert.equal(labels.resume, 'Resume/CV');
  assert.ok(!('csrf' in labels));
});

test('a sign-in form is not an application form', () => {
  assert.equal(kit.findApplicationForm(load('login.html')), null);
});

test('reads the mock ATS job from its structured data', () => {
  const job = kit.readJob(load('mock-ats-form.html'));
  assert.equal(job.title, 'Senior SDET');
  assert.equal(job.company, 'Acme Robotics');
  assert.equal(job.location, 'Remote');
  assert.match(job.description_text, /^Own Playwright and Selenium automation/);
});

test('reads the job from JSON-LD structured data first', () => {
  const doc = load('lever-like.html', 'https://jobs.lever.co/acme-robotics/123/apply?lever-source=x');
  const job = kit.readJob(doc);
  assert.equal(job.title, 'Senior QA Automation Engineer');
  assert.equal(job.company, 'Acme Robotics');
  assert.equal(job.location, 'Austin, TX, US');
  assert.match(job.description_text, /Playwright suites in TypeScript/);
  assert.equal(job.page_url, 'https://jobs.lever.co/acme-robotics/123/apply?lever-source=x');
});

test('falls back to the page and the ATS URL for title and company', () => {
  // This fixture has no structured data; its only heading is "Apply to Acme Robotics".
  const doc = load('mock-ats-form.html');
  doc.querySelectorAll('script[type="application/ld+json"]').forEach((s) => s.remove());
  const job = kit.readJob(doc, 'http://localhost:8100/acme-robotics/jobs/custom-123');
  assert.equal(job.company, 'Acme Robotics');
  assert.equal(job.title, null); // the heading names the company, not the job
  const gh = load('lever-like.html');
  gh.querySelectorAll('script[type="application/ld+json"]').forEach((s) => s.remove());
  const fromPage = kit.readJob(gh, 'https://boards.greenhouse.io/acme-robotics/jobs/4242');
  assert.equal(fromPage.title, 'Senior QA Automation Engineer');
  assert.equal(fromPage.company, 'Acme Robotics');
  assert.equal(kit.companyFromUrl('https://acme.wd5.myworkdayjobs.com/en-US/careers/job/1'), '');
  assert.equal(kit.companyFromUrl('https://acme.myworkdayjobs.com/careers/job/1'), 'Acme');
  assert.equal(kit.companyFromUrl('https://jobs.ashbyhq.com/acme-labs/abc'), 'Acme Labs');
});

test('applies a fill plan, keeps what the user typed, and refuses secrets', () => {
  const doc = load('mock-ats-form.html');
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  doc.getElementById('phone').value = '+1 555 9999'; // typed by the user already
  const seen = [];
  doc.getElementById('first_name').addEventListener('input', () => seen.push('input'));
  doc.getElementById('first_name').addEventListener('change', () => seen.push('change'));

  const report = kit.applyValues(form, [
    { name: 'first_name', label: 'First name', value: 'Jane' },
    { name: 'phone', label: 'Phone', value: '+1 555 0100' },
    { name: 'q_work_auth', label: 'Work authorization', value: 'yes' },
    { name: 'q_sponsorship', label: 'Sponsorship', value: 'No' },
    { name: 'q_why', label: 'Why', value: 'Because the work is great.' },
    { name: 'resume', label: 'Resume', value: '/etc/passwd' },
    { name: 'eeo_gender', label: 'Gender', value: 'Robot' },
    { name: 'nope', label: 'Missing', value: 'x' },
  ]);
  const result = Object.fromEntries(report.map((r) => [r.name, r.result]));
  assert.deepEqual(result, { first_name: 'filled', phone: 'kept', q_work_auth: 'filled',
    q_sponsorship: 'filled', q_why: 'filled', resume: 'refused', eeo_gender: 'no_option',
    nope: 'missing' });
  assert.equal(doc.getElementById('first_name').value, 'Jane');
  assert.deepEqual(seen, ['input', 'change']);
  assert.equal(doc.getElementById('phone').value, '+1 555 9999');
  assert.equal(doc.getElementById('q_work_auth').value, 'Yes');
  const radio = doc.querySelector('input[name="q_sponsorship"][value="No"]');
  assert.equal(radio.checked, true);
  assert.equal(doc.getElementById('eeo_gender').value, '');

  // With overwrite on, the user's value is replaced.
  kit.applyValues(form, [{ name: 'phone', label: 'Phone', value: '+1 555 0100' }],
    { overwrite: true });
  assert.equal(doc.getElementById('phone').value, '+1 555 0100');
});

test('filling never submits the form', () => {
  const doc = load('mock-ats-form.html');
  const form = kit.findApplicationForm(doc);
  let submitted = 0;
  let clicked = 0;
  form.addEventListener('submit', (e) => { submitted += 1; e.preventDefault(); });
  doc.getElementById('submit_app').addEventListener('click', () => { clicked += 1; });
  const fields = kit.extractFields(form);
  kit.applyValues(form, fields.filter((f) => f.kind !== 'file').map((f) => ({
    name: f.name, label: f.label, value: f.options[0] || 'x' })));
  assert.equal(submitted, 0);
  assert.equal(clicked, 0);
});

test('marks questions the user must answer', () => {
  const doc = load('mock-ats-form.html');
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  const marked = kit.markForUser(form, [
    { name: 'q_sponsorship', reason: 'No confirmed answer for this question' },
    { name: 'q_custom', reason: 'No confirmed answer for this question' },
  ]);
  assert.deepEqual(marked, ['q_sponsorship', 'q_custom']);
  assert.equal(doc.getElementById('q_custom').getAttribute('data-jh-needs-you'), '1');
  assert.equal(doc.querySelector('fieldset').getAttribute('data-jh-needs-you'), '1');
});

test('controls without a name or id get a stable generated key', () => {
  const dom = new JSDOM('<form><label>First name<input></label><label>Email<input type="email">' +
    '</label><label>Phone<input type="tel"></label></form>');
  const form = kit.findApplicationForm(dom.window.document);
  const first = kit.extractFields(form).map((f) => f.name);
  const second = kit.extractFields(form).map((f) => f.name);
  assert.deepEqual(first, ['jh-0', 'jh-1', 'jh-2']);
  assert.deepEqual(second, first);
  kit.applyValues(form, [{ name: 'jh-1', label: 'Email', value: 'jane@example.com' }]);
  assert.equal(dom.window.document.querySelector('input[type=email]').value, 'jane@example.com');
});

test('checkboxes and radios end up in the state the plan asks for', () => {
  const dom = new JSDOM('<form><label>First name<input name="f"></label>' +
    '<label>Email<input name="e" type="email"></label><label>Phone<input name="p" type="tel"></label>' +
    '<label><input type="checkbox" name="agree"> I agree to the privacy policy</label>' +
    '<label><input type="checkbox" name="news" checked> Send me news</label>' +
    '<fieldset><legend>Relocate?</legend><label><input type="radio" name="r" value="Yes"> Yes</label>' +
    '<label><input type="radio" name="r" value="No"> No</label></fieldset></form>');
  const doc = dom.window.document;
  const form = kit.findApplicationForm(doc);
  kit.extractFields(form);
  const changes = [];
  doc.querySelector('[name=agree]').addEventListener('change', () => changes.push('agree'));
  const report = kit.applyValues(form, [
    { name: 'agree', label: 'I agree', value: 'Yes' },
    { name: 'news', label: 'News', value: 'No' },
    { name: 'r', label: 'Relocate?', value: 'No' },
  ]);
  assert.deepEqual(report.map((r) => r.result), ['filled', 'filled', 'filled']);
  assert.equal(doc.querySelector('[name=agree]').checked, true);
  assert.equal(doc.querySelector('[name=news]').checked, false);
  assert.equal(doc.querySelector('[name=r][value=No]').checked, true);
  assert.deepEqual(changes, ['agree']); // the page hears about it exactly once

  // Already in the right state: nothing is clicked, so nothing flips back.
  kit.applyValues(form, [{ name: 'agree', label: 'I agree', value: 'Yes' }]);
  assert.equal(doc.querySelector('[name=agree]').checked, true);
  assert.deepEqual(changes, ['agree']);
});
