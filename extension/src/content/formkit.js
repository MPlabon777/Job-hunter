/*
 * Job-Hunter form kit: read an application form, read the job from the page, and fill the
 * form from a fill plan. Pure DOM code with no extension APIs, so it runs in the content
 * script and in Node tests (jsdom) alike.
 *
 * Hard rules, enforced here and not only in the UI:
 *  - Never click, submit or press anything that sends the form.
 *  - Never fill passwords, hidden inputs or CAPTCHA tokens.
 *  - Never overwrite a value the user already typed (unless asked to).
 */
(function (root, factory) {
  const kit = factory();
  if (typeof module === 'object' && module.exports) module.exports = kit;
  else root.JHFormKit = kit;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const KEY_ATTR = 'data-jh-key';
  const SKIP_TYPES = new Set(['submit', 'button', 'reset', 'image']);
  const IDENTITY = [
    /^(legal |preferred )?first name|given name/i,
    /^(legal )?last name|surname|family name/i,
    /^(full |legal |your )?name$/i,
    /e-?mail/i,
    /phone|mobile|telephone/i,
  ];
  const RESUME = /resume|résumé|\bcv\b/i;
  const CAPTCHA = 'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .g-recaptcha, .h-captcha, ' +
    'iframe[src*="turnstile"], .cf-turnstile, [data-sitekey]';

  // Required-field markers (*, ✱) are dropped so labels read like the question itself.
  const clean = (s) => (s || '').replace(/[*✱]/g, '').replace(/\s+/g, ' ').trim();
  const textOf = (el) => clean(el ? el.textContent : '');
  const norm = (s) => clean(s).toLowerCase();

  function kindOf(el) {
    if (el.tagName === 'SELECT') return 'select';
    if (el.tagName === 'TEXTAREA') return 'textarea';
    const t = (el.getAttribute('type') || 'text').toLowerCase();
    const known = ['text', 'email', 'tel', 'url', 'number', 'radio', 'checkbox', 'file', 'date',
      'hidden', 'password'];
    return known.includes(t) ? t : 'text';
  }

  function labelFor(el, scope) {
    const doc = el.ownerDocument;
    if (el.id) {
      const l = (scope || doc).querySelector(`label[for="${cssEscape(el.id)}"]`) ||
        doc.querySelector(`label[for="${cssEscape(el.id)}"]`);
      if (l) return textOf(l);
    }
    const labelledby = el.getAttribute('aria-labelledby');
    if (labelledby) {
      const t = labelledby.split(/\s+/).map((id) => textOf(doc.getElementById(id))).join(' ');
      if (clean(t)) return clean(t);
    }
    const type = kindOf(el);
    const wrap = el.closest('label');
    // A radio's own label is its option text, not the question; a checkbox's is the question.
    if (wrap && type !== 'radio') return textOf(wrap);
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    // Lever-style layouts put the question in a sibling element of the field's container.
    const box = el.closest('.application-question, .application-field, .field, .form-group, ' +
      '[class*="question"], [class*="Field"], li');
    if (box) {
      const lab = box.querySelector('.application-label, .text, legend, [class*="label"], ' +
        '[class*="Label"]');
      if (lab && !lab.contains(el)) return textOf(lab).slice(0, 500);
      const prev = box.previousElementSibling;
      if (prev && /label/i.test(prev.className || '')) return textOf(prev).slice(0, 500);
    }
    return clean(el.getAttribute('placeholder')) || clean(el.name) || clean(el.id);
  }

  function cssEscape(s) {
    if (typeof CSS !== 'undefined' && CSS.escape) return CSS.escape(s);
    return String(s).replace(/["\\\]]/g, '\\$&');
  }

  function isVisible(el) {
    if (el.type === 'file') return true; // file inputs are often visually hidden behind a button
    if (el.hidden || el.closest('[hidden], [aria-hidden="true"]')) return false;
    const view = el.ownerDocument.defaultView;
    if (!view || !view.getComputedStyle) return true;
    const st = view.getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden';
  }

  /** Every control of the form (or of the whole page) with its visible label. */
  function extractFields(root) {
    const scope = root || document;
    const out = new Map();
    let n = 0;
    for (const el of scope.querySelectorAll('input, select, textarea')) {
      if (isCombobox(el)) {
        let key = el.getAttribute(KEY_ATTR);
        if (!key) { key = el.id || el.name || `jh-${n}`; el.setAttribute(KEY_ATTR, key); }
        n += 1;
        out.set(key, { name: key, label: labelFor(el, scope).slice(0, 1000), kind: 'select',
          required: el.required || el.getAttribute('aria-required') === 'true',
          options: [], accept: null, custom: true });
        continue;
      }
      const kind = kindOf(el);
      if (SKIP_TYPES.has((el.getAttribute('type') || '').toLowerCase())) continue;
      if (el.disabled || kind === 'hidden') continue;
      if (kind !== 'file' && kind !== 'radio' && !isVisible(el)) continue;
      let key = el.getAttribute(KEY_ATTR);
      if (!key) {
        key = el.name || el.id || `jh-${n}`;
        if (out.has(key) && kind !== 'radio') key = `${key}#${n}`;
        el.setAttribute(KEY_ATTR, key);
      }
      n += 1;
      const required = el.required || el.getAttribute('aria-required') === 'true';
      if (kind === 'radio') {
        const legend = textOf(el.closest('fieldset')?.querySelector('legend')) ||
          textOf(el.closest('[role="radiogroup"]')?.querySelector('[class*="label"], legend'));
        const opt = textOf(el.closest('label')) || labelFor(el, scope) || el.value;
        const prev = out.get(key);
        if (prev) { prev.options.push(opt); prev.required = prev.required || required; continue; }
        out.set(key, { name: key, label: legend || clean(el.name), kind, required,
          options: [opt], accept: null });
        continue;
      }
      const options = kind === 'select'
        ? [...el.options].filter((o) => o.value !== '').map((o) => clean(o.textContent)) : [];
      const field = { name: key, label: labelFor(el, scope).slice(0, 1000), kind, required,
        options, accept: el.getAttribute('accept') };
      const max = parseInt(el.getAttribute('maxlength') || '', 10);
      if (max > 0) field.max_length = max;
      out.set(key, field);
    }
    return [...out.values()];
  }

  /** The form that looks like a job application, or null. Login and search forms are not. */
  function findApplicationForm(doc) {
    const d = doc || document;
    const candidates = [...d.querySelectorAll('form')];
    if (!candidates.length) candidates.push(d.body);
    let best = null;
    let bestScore = 0;
    for (const form of candidates) {
      if (!form) continue;
      const controls = [...form.querySelectorAll('input, select, textarea')];
      if (controls.some((c) => kindOf(c) === 'password')) continue;
      const labels = controls.filter((c) => kindOf(c) !== 'hidden')
        .map((c) => `${labelFor(c, form)} ${c.name || ''}`.replace(/_/g, ' '));
      const identity = IDENTITY.filter((re) => labels.some((l) => re.test(l))).length;
      const resume = controls.some((c) => kindOf(c) === 'file' &&
        RESUME.test(`${labelFor(c, form)} ${c.name || ''}`));
      const score = identity + (resume ? 2 : 0);
      if (((resume && identity >= 1) || identity >= 3) && score > bestScore) {
        best = form;
        bestScore = score;
      }
    }
    return best;
  }

  function hasCaptcha(root) {
    return !!(root || document).querySelector(CAPTCHA);
  }

  // ---- the job behind the page ----------------------------------------------------------

  function htmlToText(html, doc) {
    const d = doc || document;
    const div = d.createElement('div');
    div.innerHTML = html || '';
    return clean(div.textContent);
  }

  function jsonLdJob(doc) {
    for (const s of doc.querySelectorAll('script[type="application/ld+json"]')) {
      let data;
      try { data = JSON.parse(s.textContent); } catch { continue; }
      const items = Array.isArray(data) ? data : (data['@graph'] || [data]);
      for (const it of items) {
        if (it && (it['@type'] === 'JobPosting' ||
            (Array.isArray(it['@type']) && it['@type'].includes('JobPosting')))) return it;
      }
    }
    return null;
  }

  function meta(doc, name) {
    const el = doc.querySelector(`meta[property="${name}"], meta[name="${name}"]`);
    return el ? clean(el.getAttribute('content')) : '';
  }

  function titleCase(slug) {
    return slug.replace(/[-_]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()).trim();
  }

  /** Company from well-known ATS URLs: boards.greenhouse.io/acme/jobs/1 → Acme. */
  function companyFromUrl(url) {
    let u;
    try { u = new URL(url); } catch { return ''; }
    const seg = u.pathname.split('/').filter(Boolean);
    const host = u.hostname;
    if (/greenhouse\.io$/.test(host) && seg[0] && seg[0] !== 'embed') return titleCase(seg[0]);
    if (/greenhouse\.io$/.test(host)) return titleCase(u.searchParams.get('for') || '');
    if (/(lever\.co|ashbyhq\.com|workable\.com|recruitee\.com|breezy\.hr)$/.test(host) && seg[0]) {
      return titleCase(seg[0]);
    }
    const sub = host.match(/^([a-z0-9-]+)\.(myworkdayjobs|bamboohr|jobs\.personio|teamtailor)/);
    if (sub) return titleCase(sub[1]);
    return '';
  }

  function locationOf(job) {
    const loc = job && job.jobLocation;
    const first = Array.isArray(loc) ? loc[0] : loc;
    const a = first && first.address;
    if (!a) return '';
    if (typeof a === 'string') return a;
    return [a.addressLocality, a.addressRegion, a.addressCountry && (a.addressCountry.name ||
      a.addressCountry)].filter((x) => typeof x === 'string' && x).join(', ');
  }

  /** Title, company, location and description, from structured data first, then the page. */
  function readJob(doc, url) {
    const d = doc || document;
    const pageUrl = url || d.location.href;
    const ld = jsonLdJob(d);
    const h1 = textOf(d.querySelector('.posting-headline h2, h1.app-title, h1'));
    let title = clean(ld && ld.title) || h1 || meta(d, 'og:title') || clean(d.title);
    title = title.replace(/^(apply( now)?( to| for)?|job application for)\s+/i, '');
    const org = ld && ld.hiringOrganization;
    let company = clean(org && (org.name || org)) || companyFromUrl(pageUrl) ||
      meta(d, 'og:site_name') || textOf(d.querySelector('.company-name'));
    company = company.replace(/^at\s+/i, '');
    // "Apply to Acme" headings name the company, not the job.
    const applyTo = h1.match(/^apply(?: now)? (?:to|at) (.+)$/i);
    if (applyTo) {
      if (!company) company = clean(applyTo[1]);
      if (norm(title) === norm(applyTo[1]) || norm(title) === norm(h1)) title = '';
    }
    // "Senior SDET at Acme" style titles carry the company too.
    const at = title.match(/^(.*?)\s+(?:at|@|-|–|\|)\s+([^|–-]+)$/);
    if (at && company && at[2].toLowerCase().includes(company.toLowerCase())) title = clean(at[1]);
    if (!company && at) { title = clean(at[1]); company = clean(at[2]); }
    const location = locationOf(ld) ||
      textOf(d.querySelector('.posting-categories .location, .location, [class*="location"]'));
    let description = ld && ld.description ? htmlToText(ld.description, d) : '';
    if (!description) {
      const main = d.querySelector('#content, .posting-page, [class*="description"], main, ' +
        'article') || d.body;
      description = clean(main ? (main.innerText || main.textContent) : '');
    }
    return {
      page_url: pageUrl,
      title: title.slice(0, 300) || null,
      company: company.slice(0, 255) || null,
      location: location.slice(0, 300) || null,
      description_text: description.slice(0, 20000) || null,
    };
  }

  // ---- filling --------------------------------------------------------------------------

  function find(root, key) {
    return [...(root || document).querySelectorAll(`[${KEY_ATTR}="${cssEscape(key)}"]`)];
  }

  function fire(el, type) {
    const view = el.ownerDocument.defaultView;
    const Ev = type === 'click' ? view.MouseEvent : view.Event;
    el.dispatchEvent(new Ev(type, { bubbles: true, cancelable: true }));
  }

  /** Set a value the way a person typing would, so React/Vue-controlled inputs notice it. */
  function setNativeValue(el, value) {
    const view = el.ownerDocument.defaultView;
    const proto = el.tagName === 'TEXTAREA' ? view.HTMLTextAreaElement.prototype
      : el.tagName === 'SELECT' ? view.HTMLSelectElement.prototype
        : view.HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, value); else el.value = value;
    fire(el, 'input');
    fire(el, 'change');
    fire(el, 'blur');
  }

  function chooseOption(select, wanted) {
    const w = norm(wanted);
    const opts = [...select.options];
    return opts.find((o) => norm(o.textContent) === w) || opts.find((o) => norm(o.value) === w) ||
      null;
  }

  function radioLabel(el) {
    return clean(el.closest('label') ? el.closest('label').textContent : '') ||
      labelFor(el) || el.value;
  }

  // ---- custom dropdowns (react-select and other ARIA comboboxes) ------------------------

  /** A text input that is really a dropdown, like Greenhouse's react-select questions. */
  function isCombobox(el) {
    return el.tagName === 'INPUT' && el.getAttribute('role') === 'combobox' &&
      kindOf(el) !== 'hidden';
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function comboBox(el) {
    return el.closest('.select__container, [class*="select__container"], ' +
      '[class*="select-shell"], [data-provides="select"]') ||
      el.closest('[class*="container"]') || el.parentElement;
  }

  function comboOptions(el) {
    const doc = el.ownerDocument;
    const ids = `${el.getAttribute('aria-controls') || ''} ${el.getAttribute('aria-owns') || ''}`
      .trim().split(/\s+/).filter(Boolean);
    for (const id of ids) {
      const list = doc.getElementById(id);
      if (list) {
        const opts = [...list.querySelectorAll('[role="option"]')];
        if (opts.length) return opts;
      }
    }
    const box = comboBox(el);
    const local = box ? [...box.querySelectorAll('[role="option"], [class*="__option"]')] : [];
    if (local.length) return local;
    // Menus portalled to <body>: the only open listbox on the page.
    const lists = [...doc.querySelectorAll('[role="listbox"]')].filter((l) => isVisible(l));
    return lists.length === 1 ? [...lists[0].querySelectorAll('[role="option"]')] : [];
  }

  function key(el, k) {
    const view = el.ownerDocument.defaultView;
    el.dispatchEvent(new view.KeyboardEvent('keydown', { key: k, code: k, bubbles: true,
      cancelable: true }));
  }

  function mouse(el, type) {
    const view = el.ownerDocument.defaultView;
    el.dispatchEvent(new view.MouseEvent(type, { bubbles: true, cancelable: true, button: 0 }));
  }

  async function openCombo(el) {
    el.focus();
    key(el, 'ArrowDown');
    await sleep(60);
    if (comboOptions(el).length) return comboOptions(el);
    const control = el.closest('[class*="control"]') || comboBox(el);
    if (control) mouse(control, 'mousedown');
    await sleep(120);
    return comboOptions(el);
  }

  async function closeCombo(el) {
    key(el, 'Escape');
    el.blur();
    await sleep(30);
  }

  /** Read the options of each custom dropdown by opening it briefly. */
  async function readComboOptions(fields, root) {
    for (const f of fields) {
      if (!f.custom) continue;
      const el = find(root, f.name)[0];
      if (!el) continue;
      const opts = await openCombo(el);
      f.options = opts.map((o) => clean(o.textContent)).filter(Boolean).slice(0, 500);
      await closeCombo(el);
    }
    for (const f of fields) delete f.custom;
    return fields;
  }

  function comboSelected(el) {
    const box = comboBox(el);
    if (!box) return '';
    const v = box.querySelector('[class*="single-value"], [class*="singleValue"], ' +
      '[class*="multi-value__label"]');
    return v ? clean(v.textContent) : '';
  }

  function pick(options, wanted) {
    const w = norm(wanted);
    const exact = options.filter((o) => norm(o.textContent) === w);
    if (exact.length) return exact[0];
    const starts = options.filter((o) => norm(o.textContent).startsWith(w));
    if (starts.length === 1) return starts[0];
    const has = options.filter((o) => norm(o.textContent).includes(w));
    return has.length === 1 ? has[0] : null;
  }

  /** Choose a value in a custom dropdown the way a person would, then check it took. */
  async function fillCombobox(el, value, overwrite) {
    if (!overwrite && comboSelected(el)) return 'kept';
    let option = pick(await openCombo(el), value);
    if (!option) {
      // Search-as-you-type dropdowns (cities, schools) list matches only after typing.
      setNativeValue(el, value);
      await sleep(400);
      option = pick(comboOptions(el), value);
    }
    if (!option) { await closeCombo(el); return 'no_option'; }
    mouse(option, 'mousedown');
    option.click();
    await sleep(60);
    const chosen = comboSelected(el);
    if (!chosen && el.getAttribute('aria-expanded') === 'true') await closeCombo(el);
    el.blur();
    return norm(chosen) === norm(option.textContent) ? 'filled' : 'failed';
  }

  /** applyValues plus custom dropdowns, which need to be opened and clicked. */
  async function applyAll(root, values, opts) {
    const report = applyValues(root, values, opts);
    for (const r of report) {
      if (r.result !== 'custom') continue;
      const el = find(root, r.name)[0];
      const v = values.find((x) => x.name === r.name);
      r.result = await fillCombobox(el, v.value, !!(opts && opts.overwrite));
    }
    return report;
  }

  /**
   * Apply plan.values to the form. Returns what happened to each field, so the panel can
   * say it. Files are attached separately (attachFile) because they arrive asynchronously.
   */
  function applyValues(root, values, opts) {
    const overwrite = !!(opts && opts.overwrite);
    const report = [];
    for (const v of values || []) {
      const els = find(root, v.name);
      if (!els.length) { report.push({ name: v.name, label: v.label, result: 'missing' }); continue; }
      const el = els[0];
      if (isCombobox(el)) { report.push({ name: v.name, label: v.label, result: 'custom' }); continue; }
      const kind = kindOf(el);
      if (kind === 'password' || kind === 'hidden' || kind === 'file' ||
          SKIP_TYPES.has(kind)) {
        report.push({ name: v.name, label: v.label, result: 'refused' });
        continue;
      }
      if (kind === 'radio') {
        if (!overwrite && els.some((r) => r.checked)) {
          report.push({ name: v.name, label: v.label, result: 'kept' }); continue;
        }
        const target = els.find((r) => norm(radioLabel(r)) === norm(v.value) ||
          norm(r.value) === norm(v.value));
        if (!target) { report.push({ name: v.name, label: v.label, result: 'no_option' }); continue; }
        setChecked(target, true);
        report.push({ name: v.name, label: v.label, result: target.checked ? 'filled' : 'failed' });
        continue;
      }
      if (kind === 'checkbox') {
        const want = /^(yes|y|true|1|checked|agree)$/i.test(clean(v.value));
        setChecked(el, want);
        report.push({ name: v.name, label: v.label,
          result: el.checked === want ? 'filled' : 'failed' });
        continue;
      }
      if (kind === 'select') {
        if (!overwrite && el.value) { report.push({ name: v.name, label: v.label, result: 'kept' }); continue; }
        const opt = chooseOption(el, v.value);
        if (!opt) { report.push({ name: v.name, label: v.label, result: 'no_option' }); continue; }
        setNativeValue(el, opt.value);
        report.push({ name: v.name, label: v.label, result: 'filled' });
        continue;
      }
      if (!overwrite && clean(el.value)) {
        report.push({ name: v.name, label: v.label, result: 'kept' });
        continue;
      }
      setNativeValue(el, v.value);
      report.push({ name: v.name, label: v.label, result: 'filled' });
    }
    return report;
  }

  /**
   * Put a checkbox or radio into the wanted state the way a person would: one real click,
   * which toggles it and fires click, input and change itself. Never set .checked and then
   * click: the click toggles it straight back. If the page cancels the click, fall back to
   * setting the state and announcing the change.
   */
  function setChecked(el, want) {
    if (el.checked === want) return;
    el.click();
    if (el.checked !== want) {
      el.checked = want;
      fire(el, 'input');
      fire(el, 'change');
    }
  }

  function base64ToBytes(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  /** Put a downloaded document into a file input, as if the user had picked it. */
  function attachFile(root, key, file) {
    const el = find(root, key)[0];
    if (!el || kindOf(el) !== 'file') return 'missing';
    if (el.files && el.files.length && !file.overwrite) return 'kept';
    const view = el.ownerDocument.defaultView;
    const blob = new view.File([base64ToBytes(file.base64)], file.filename,
      { type: file.contentType || 'application/octet-stream' });
    const dt = new view.DataTransfer();
    dt.items.add(blob);
    el.files = dt.files;
    fire(el, 'input');
    fire(el, 'change');
    return 'attached';
  }

  /** Outline questions the user has to answer, and say why next to them. */
  function markForUser(root, escalations) {
    const marked = [];
    for (const e of escalations || []) {
      const els = find(root, e.name);
      if (!els.length) continue;
      const el = els[0];
      const target = el.type === 'radio' ? (el.closest('fieldset') || el.parentElement)
        : isCombobox(el) ? (el.closest('[class*="control"]') || el) : el;
      target.style.outline = '2px solid #d97706';
      target.style.outlineOffset = '2px';
      target.setAttribute('title', `Job-Hunter: ${e.reason}`);
      target.setAttribute('data-jh-needs-you', '1');
      marked.push(e.name);
    }
    return marked;
  }

  return {
    KEY_ATTR, extractFields, findApplicationForm, hasCaptcha, readJob, companyFromUrl,
    applyValues, applyAll, readComboOptions, isCombobox, attachFile, markForUser, labelFor,
  };
});
