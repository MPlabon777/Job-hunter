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
  // Text a person sees: not icons (an <svg>'s fallback text such as "SVGs not supported by
  // this browser"), scripts, or parts hidden from view or from screen readers.
  const UNSEEN = new Set(['SVG', 'svg', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TITLE']);
  function seenText(node) {
    if (!node) return '';
    if (node.nodeType === 3) return node.nodeValue;
    if (node.nodeType !== 1) return '';
    if (UNSEEN.has(node.tagName) || node.hidden || node.getAttribute('aria-hidden') === 'true') {
      return '';
    }
    const view = node.ownerDocument && node.ownerDocument.defaultView;
    if (view && view.getComputedStyle && node.style !== undefined) {
      const st = view.getComputedStyle(node);
      if (st.display === 'none' || st.visibility === 'hidden') return '';
    }
    let out = '';
    for (const c of node.childNodes) out += seenText(c);
    return out;
  }
  const textOf = (el) => clean(seenText(el));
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
      if (l && textOf(l)) return textOf(l); // an icon-only drop zone label says nothing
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
        const legend = radioQuestion(el);
        const opt = radioOption(el, scope);
        const group = el.closest('fieldset, [role="radiogroup"]');
        const groupRequired = !!group && (group.getAttribute('aria-required') === 'true' ||
          group.hasAttribute('required'));
        if (groupRequired && !required) el.setAttribute('aria-required', 'true');
        const prev = out.get(key);
        if (prev) { prev.options.push(opt); prev.required = prev.required || required; continue; }
        out.set(key, { name: key, label: legend || clean(el.name), kind, required,
          options: [opt], accept: null, required: required || groupRequired });
        continue;
      }
      if (kind === 'file') {
        const field = { name: key, label: fileLabel(el, scope), kind, required, options: [],
          accept: el.getAttribute('accept') };
        out.set(key, field);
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

  // Words that mark a page as part of a job application, in its address, title or heading.
  const JOB_PAGE = /\b(apply|applying|application|applicant|career|careers|jobs?|position|vacanc|opening|recruit|hiring|candidate|talent)/i;
  // Forms that are never applications, by their wording.
  const NOT_APPLICATION = /\b(newsletter|subscribe|log ?in|sign ?in|sign ?up|search|job alert|password)\b/i;

  /** Controls a person would fill in (not hidden, not buttons). */
  function fillable(scope) {
    return [...scope.querySelectorAll('input, select, textarea')].filter((c) => {
      const k = kindOf(c);
      return k !== 'hidden' && !SKIP_TYPES.has((c.getAttribute('type') || '').toLowerCase()) &&
        (c.getAttribute('type') || '').toLowerCase() !== 'search' && !c.closest('[role="search"]');
    });
  }

  /** How much a block of controls looks like a job application (0 = not at all). */
  function applicationScore(scope, opts) {
    const controls = fillable(scope);
    if (!controls.length) return 0;
    if (scope.querySelector('input[type="password"]')) return 0; // sign-ins are never automated
    const labels = controls.map((c) => `${labelFor(c, scope)} ${c.name || ''}`.replace(/_/g, ' '));
    const identity = IDENTITY.filter((re) => labels.some((l) => re.test(l))).length;
    const resume = controls.some((c) => kindOf(c) === 'file' &&
      RESUME.test(`${labelFor(c, scope)} ${c.name || ''}`));
    // Questions: choices and long answers count on a later step of an application; on their
    // own only questions that are worded as one or marked required count, so a job-search
    // page's filter dropdowns are not mistaken for an application.
    const anyQ = new Set();
    const askedQ = new Set();
    controls.forEach((c, i) => {
      const k = kindOf(c);
      if (k === 'file') return;
      const id = c.name || c.id || `#${i}`;
      const radioQ = k === 'radio' ? textOf(c.closest('fieldset')?.querySelector('legend')) : '';
      const asked = /\?\s*$/.test(labels[i].trim()) || /\?\s*$/.test(radioQ) || c.required ||
        c.getAttribute('aria-required') === 'true';
      if (asked) askedQ.add(id);
      if (k === 'select' || k === 'radio' || k === 'textarea' || isCombobox(c) || asked) anyQ.add(id);
    });
    const questions = askedQ.size;
    const jobPage = !!(opts && opts.jobPage);
    const continuing = !!(opts && opts.continuing);
    const looksLike = (resume && identity >= 1) || identity >= 3 ||
      (jobPage && identity >= 2) || (jobPage && identity >= 1 && questions >= 1) ||
      (jobPage && questions >= 3) || (continuing && (identity >= 1 || anyQ.size >= 1 || resume));
    if (!looksLike) return 0;
    if (!resume && identity < 3 && controls.length <= 3) {
      // A short form: make sure it is not a newsletter, search or sign-up box.
      const text = norm(`${scope.getAttribute && (scope.getAttribute('action') || '')} ` +
        `${scope.id || ''} ${scope.className || ''} ${labels.join(' ')} ` +
        [...scope.querySelectorAll('button, input[type="submit"]')]
          .map((b) => `${b.textContent || ''} ${b.value || ''}`).join(' '));
      if (NOT_APPLICATION.test(text) && !continuing) return 0;
    }
    return 1 + identity + (resume ? 2 : 0) + Math.min(anyQ.size, 10) / 10;
  }

  /** Whether the page's address, title or main heading speaks of a job application. */
  function isJobPage(doc) {
    const d = doc || document;
    const h = textOf(d.querySelector('h1'));
    return JOB_PAGE.test(`${d.location ? d.location.href : ''} ${d.title || ''} ${h}`.replace(/[-_/]/g, ' ')) ||
      !!jsonLdJob(d);
  }

  /**
   * The form that looks like a job application, or null. Login, search and newsletter forms
   * are not. Works on any site: a <form>, or on sites built without one, the block of the page
   * that holds the fields. opts.continuing says this tab is already part-way through an
   * application, so a later step with only questions on it counts too.
   */
  function findApplicationForm(doc, opts) {
    const d = doc || document;
    if (!d.body) return null;
    const o = { jobPage: isJobPage(d), continuing: !!(opts && opts.continuing) };
    let best = null;
    let bestScore = 0;
    for (const form of d.querySelectorAll('form')) {
      const score = applicationScore(form, o);
      if (score > bestScore) { best = form; bestScore = score; }
    }
    if (best) return best;
    // No <form> qualifies: React and Workday-style pages often have none. Use the smallest
    // block that holds every fillable control outside forms.
    const loose = fillable(d.body).filter((c) => !c.closest('form') && isVisible(c));
    if (!loose.length) return null;
    let block = loose[0].parentElement;
    while (block && block !== d.body && !loose.every((c) => block.contains(c))) {
      block = block.parentElement;
    }
    block = block || d.body;
    return applicationScore(block, o) > 0 ? block : null;
  }

  /**
   * A job's id in its address, when it has one (Greenhouse, Lever, Workday, most career
   * sites), so later steps of the same application can be told from another job's form.
   */
  function jobRefOf(url) {
    let u;
    try { u = new URL(url); } catch { return null; }
    const q = u.searchParams;
    for (const k of ['gh_jid', 'token', 'jobId', 'job_id', 'jobid', 'jid', 'reqId', 'req',
      'requisitionId', 'id']) {
      const v = q.get(k);
      if (v && /\d{3,}|^[0-9a-f-]{20,}$/i.test(v)) return `${k === 'token' ? 'gh_jid' : k}:${v}`;
    }
    const lever = u.pathname.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);
    if (lever) return `uuid:${lever[0].toLowerCase()}`;
    const wd = u.pathname.match(/_(R-?\d{3,}[\w-]*|JR-?\d{3,}[\w-]*|\d{4,})(?:\/|$)/i);
    if (wd) return `req:${wd[1]}`;
    const seg = u.pathname.match(/\/(?:jobs?|positions?|postings?|openings?|careers?|requisitions?|vacanc\w*)\/(?:[^/]*\/)*?([\w-]*\d{3,}[\w-]*)/i);
    return seg ? `path:${seg[1]}` : null;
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

  /** The company of its own career site, from the domain: careers.northwind.com → Northwind. */
  function companyFromHost(url) {
    let host;
    try { host = new URL(url).hostname; } catch { return ''; }
    if (!host.includes('.') || /^[\d.]+$/.test(host) || /^\[/.test(host)) return '';
    const parts = host.split('.');
    if (parts.length < 2) return '';
    // Two-part public suffixes: acme.co.uk, acme.com.au.
    const n = /^(co|com|org|net|ac|gov)$/.test(parts[parts.length - 2]) && parts.length > 2 ? 3 : 2;
    return titleCase(parts[parts.length - n] || '');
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
    // "Senior QA Engineer - Skylight Frame": the tab title names the job, then the company.
    if (!company && title) {
      const m = clean(d.title).match(/^(.+?)\s+(?:at|@|-|–|—|\||·)\s+(.+)$/);
      if (m && norm(m[1]) === norm(title) && !/^(careers?|jobs?|apply)$/i.test(clean(m[2]))) {
        company = clean(m[2].split(/\s+[|–—·]\s+/)[0]);
      }
    }
    // A company's own career site: "Careers at Northwind" in the tab title, or its domain.
    if (!company) {
      const m = clean(d.title).match(/\b(?:careers?|jobs?|work|working)\s+(?:at|@|with)\s+([^|–\-:]+)/i) ||
        clean(d.title).match(/[|–-]\s*([^|–-]+?)\s+(?:careers?|jobs)\s*$/i);
      company = m ? clean(m[1]) : companyFromHost(pageUrl);
    }
    company = company.replace(/^(?:careers?|jobs?)\s+(?:at|@)\s+/i, '');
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

  function radioLabel(el) { return radioOption(el); }

  /** The question a group of radio buttons asks: its legend, or the group's ARIA label. */
  function radioQuestion(el) {
    const doc = el.ownerDocument;
    const fieldset = el.closest('fieldset');
    const legend = textOf(fieldset && fieldset.querySelector('legend'));
    if (legend) return legend;
    const group = el.closest('[role="radiogroup"], fieldset');
    if (group) {
      const ids = (group.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
      const t = clean(ids.map((id) => textOf(doc.getElementById(id))).join(' '));
      if (t) return t;
      if (group.getAttribute('aria-label')) return clean(group.getAttribute('aria-label'));
      const lab = group.querySelector('[class*="label"]:not([role="radio"])');
      if (lab && !lab.contains(el) && textOf(lab)) return textOf(lab);
    }
    return '';
  }

  /** One radio button's own choice text ("Yes"), never the question. */
  function radioOption(el, scope) {
    const lab = el.closest('label');
    if (lab && textOf(lab)) return textOf(lab);
    if (el.id) {
      const l = el.ownerDocument.querySelector(`label[for="${cssEscape(el.id)}"]`);
      if (l && textOf(l)) return textOf(l);
    }
    // Workable-style options: <div role="radio"><input type="radio"><span>YES</span></div>
    const opt = el.closest('[role="radio"]');
    if (opt && textOf(opt)) return textOf(opt);
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const parent = el.parentElement;
    if (parent && parent.querySelectorAll('input[type="radio"]').length === 1 && textOf(parent)) {
      return textOf(parent);
    }
    return labelFor(el, scope) || el.value;
  }

  /**
   * A file input's label, made recognisable: drop zones often carry only an icon, so the
   * input's own name, id or data-ui ("resume") says what it is for. A single document upload
   * on an application, with nothing else said about it, is the resume.
   */
  function fileLabel(el, scope) {
    const label = labelFor(el, scope).slice(0, 1000);
    if (RESUME.test(label) || /cover/i.test(label)) return label;
    const hint = `${el.name || ''} ${el.id || ''} ${el.getAttribute('data-ui') || ''} ` +
      `${el.getAttribute('data-testid') || ''}`.replace(/[_-]/g, ' ');
    if (/cover/i.test(hint)) return 'Cover letter';
    if (RESUME.test(hint)) return 'Resume';
    const files = (scope || el.ownerDocument).querySelectorAll('input[type="file"]');
    const docs = /pdf|doc|rtf|txt|odt/i.test(el.getAttribute('accept') || '') ||
      !el.getAttribute('accept');
    const other = /photo|picture|image|avatar|transcript|portfolio|certificat|sample|id\b/i;
    if (files.length === 1 && docs && !other.test(`${label} ${hint}`)) return 'Resume';
    return label;
  }

  // ---- custom dropdowns (react-select and other ARIA comboboxes) ------------------------

  /** A text input that is really a dropdown, like Greenhouse's react-select questions. */
  function isCombobox(el) {
    return el.tagName === 'INPUT' && el.getAttribute('role') === 'combobox' &&
      kindOf(el) !== 'hidden';
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const CONTROLS = 'input:not([type="hidden"]), select, textarea, [role="combobox"]';

  /**
   * The dropdown's own wrapper: a known react-select class, or else the largest ancestor that
   * holds no other form control. Never a page-wide "container", which would also hold other
   * questions and, on Greenhouse, the phone field's list of ~240 countries.
   */
  function comboBox(el) {
    const known = el.closest('.select__container, [class*="select__container"], ' +
      '[data-provides="select"]');
    if (known && known.querySelectorAll(CONTROLS).length === 1) return known;
    let box = el.parentElement;
    while (box && box.parentElement && box.parentElement.tagName !== 'FORM' &&
           box.parentElement.tagName !== 'BODY' &&
           box.parentElement.querySelectorAll(CONTROLS).length === 1) {
      box = box.parentElement;
    }
    return box;
  }

  // The options already on the page before a dropdown was opened (other dropdowns, the phone
  // field's country list). The opened dropdown's options are the ones that appear after.
  const optionsBefore = new WeakMap();

  /** Options that are surely this dropdown's: the list it names, or ones that just appeared. */
  function ownOptions(el) {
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
    const before = optionsBefore.get(el);
    if (before) {
      const fresh = [...doc.querySelectorAll('[role="option"]')].filter((o) => !before.has(o));
      if (fresh.length) return fresh;
    }
    return [];
  }

  function comboOptions(el) {
    const own = ownOptions(el);
    if (own.length) return own;
    const doc = el.ownerDocument;
    const box = comboBox(el);
    const local = box ? [...box.querySelectorAll('[role="option"], [class*="__option"]')]
      .filter((o) => isVisible(o)) : [];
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

  /** Wait until check() is truthy, for at most ms. Returns its last value. */
  async function until(check, ms) {
    const end = Date.now() + ms;
    let v = check();
    while (!v && Date.now() < end) { await sleep(10); v = check(); }
    return v;
  }

  async function openCombo(el) {
    optionsBefore.set(el, new Set(el.ownerDocument.querySelectorAll('[role="option"]')));
    el.focus();
    key(el, 'ArrowDown');
    // Only options that are surely this dropdown's end the wait early; the looser guesses in
    // comboOptions could pick up another list before this one has opened.
    await until(() => ownOptions(el).length, 60);
    if (comboOptions(el).length) return comboOptions(el);
    const control = el.closest('[class*="control"]') || comboBox(el);
    if (control) mouse(control, 'mousedown');
    await until(() => ownOptions(el).length, 120);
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

  /**
   * The option for a wanted value: the same text, or (for search-as-you-type lists like
   * cities) the one option that starts with it. Never an option that merely contains it, and
   * for sensitive questions only the same text: "Male" must not become "Cisgender male".
   */
  function pick(options, wanted, strict) {
    const w = norm(wanted);
    const exact = options.filter((o) => norm(o.textContent) === w);
    if (exact.length) return exact[0];
    if (strict) return null;
    const starts = options.filter((o) => norm(o.textContent).startsWith(w));
    return starts.length === 1 ? starts[0] : null;
  }

  /** Choose a value in a custom dropdown the way a person would, then check it took. */
  async function fillCombobox(el, value, overwrite, strict) {
    if (!overwrite && comboSelected(el)) return 'kept';
    let option = pick(await openCombo(el), value, strict);
    if (!option) {
      // Search-as-you-type dropdowns (cities, schools) list matches only after typing.
      setNativeValue(el, value);
      await until(() => pick(ownOptions(el), value, true), 400);
      // A lookup over the network can take longer to show anything at all.
      if (!comboOptions(el).length) await until(() => ownOptions(el).length, 1200);
      option = pick(comboOptions(el), value, strict);
    }
    if (!option) { await closeCombo(el); return 'no_option'; }
    mouse(option, 'mousedown');
    option.click();
    await until(() => norm(comboSelected(el)) === norm(option.textContent), 250);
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
      r.result = await fillCombobox(el, v.value, !!(opts && opts.overwrite), !!v.sensitive);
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

  // ---- pages that load late ---------------------------------------------------------------

  /**
   * Wait until the page has finished loading and its DOM has stopped changing for quietMs,
   * or until maxMs has passed. Single-page apps (React, Remix, Next) often render the form
   * from the server first and then hydrate it, which can replace every node, and with them
   * anything filled in or inserted before. Records for which ignore(record) is true do not count.
   */
  function waitForSettle(doc, opts) {
    const d = doc || document;
    const o = { quietMs: 1200, maxMs: 15000, ignore: null, ...opts };
    const view = d.defaultView;
    return new Promise((resolve) => {
      const started = Date.now();
      let quiet = null;
      let done = false;
      const finish = (why) => {
        if (done) return;
        done = true;
        observer.disconnect();
        clearTimeout(quiet);
        clearTimeout(cap);
        view.removeEventListener('load', arm);
        resolve({ settled: why === 'quiet', waitedMs: Date.now() - started });
      };
      const arm = () => {
        clearTimeout(quiet);
        if (d.readyState === 'complete') quiet = setTimeout(() => finish('quiet'), o.quietMs);
      };
      const observer = new view.MutationObserver((records) => {
        if (o.ignore && records.every((r) => o.ignore(r))) return;
        arm();
      });
      observer.observe(d.documentElement, { childList: true, subtree: true });
      view.addEventListener('load', arm);
      const cap = setTimeout(() => finish('timeout'), o.maxMs);
      arm();
    });
  }

  /**
   * Which of the values filled earlier are no longer in the form: the page re-rendered and
   * cleared them, or replaced the field with a fresh one. Only empty fields count, so an
   * answer the user changed is never "restored"; skip names the user touched.
   */
  function clearedValues(root, values, skip) {
    const out = [];
    for (const v of values || []) {
      if (skip && skip.has(v.name)) continue;
      const els = find(root, v.name);
      if (!els.length) continue;
      const el = els[0];
      if (isCombobox(el)) { if (!comboSelected(el)) out.push(v); continue; }
      const kind = kindOf(el);
      if (kind === 'radio') { if (!els.some((r) => r.checked)) out.push(v); continue; }
      if (kind === 'checkbox') {
        const want = /^(yes|y|true|1|checked|agree)$/i.test(clean(v.value));
        if (el.checked !== want) out.push(v);
        continue;
      }
      if (kind === 'file' || kind === 'password' || kind === 'hidden') continue;
      if (!clean(el.value)) out.push(v);
    }
    return out;
  }

  /** What the user has answered in this field, in the words the form shows ('' if nothing). */
  function answerOf(root, key) {
    const els = find(root, key);
    if (!els.length) return '';
    const el = els[0];
    if (isCombobox(el)) return comboSelected(el);
    const kind = kindOf(el);
    if (kind === 'radio') { const r = els.find((x) => x.checked); return r ? radioLabel(r) : ''; }
    if (kind === 'checkbox') return el.checked ? 'Yes' : '';
    if (kind === 'select') return el.value ? clean(el.selectedOptions[0].textContent) : '';
    if (kind === 'file' || kind === 'password' || kind === 'hidden') return '';
    return String(el.value || '').trim();
  }

  /** Whether a file input that was given a document has lost it. */
  function fileCleared(root, key) {
    const el = find(root, key)[0];
    return !!el && kindOf(el) === 'file' && !(el.files && el.files.length);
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

  // A site refusing the submission or the browser ("We couldn't process your request.
  // Please access the application from a different browser and try again.").
  const REFUSED = /\b(from|use|using|try|switch to|open (it|this) in) (a |an )?(different|another|other|supported) browser\b(?!s)|(unusual|suspicious|automated) (traffic|activity|requests|queries)|(bot|automation|automated access) (was )?detected|verify (that )?you are (a )?human|are you a robot|access (to this page )?(has been )?denied/i;

  /** The sentence(s) of page text that refuse the submission, or ''. */
  function refusalIn(text) {
    const t = clean(text || '');
    if (!REFUSED.test(t)) return '';
    const sentences = t.split(/(?<=[.!?])\s+/);
    const i = sentences.findIndex((x) => REFUSED.test(x));
    // The sentence before usually says what happened ("We couldn't process your request.").
    return sentences.slice(Math.max(0, i - 1), i + 1).join(' ').slice(0, 240);
  }

  /**
   * Outline answers Job-Hunter drafted for written questions, so the user reads and edits
   * them before submitting. The outline goes once the user types in the field.
   */
  function markDraft(root, names) {
    const marked = [];
    for (const name of names || []) {
      const el = find(root, name)[0];
      if (!el) continue;
      el.style.outline = '2px dashed #2563eb';
      el.style.outlineOffset = '2px';
      el.setAttribute('title', 'Job-Hunter draft from your verified experience: check and edit it');
      el.setAttribute('data-jh-draft', '1');
      if (!el.__jhDraftWatch) {
        el.__jhDraftWatch = true;
        el.addEventListener('input', (e) => {
          if (!e.isTrusted) return;
          el.style.outline = '';
          el.removeAttribute('data-jh-draft');
        });
      }
      marked.push(name);
    }
    return marked;
  }

  return {
    KEY_ATTR, extractFields, findApplicationForm, isJobPage, jobRefOf, hasCaptcha, readJob, companyFromUrl,
    applyValues, applyAll, readComboOptions, isCombobox, attachFile, markForUser, markDraft, refusalIn, labelFor,
    waitForSettle, clearedValues, fileCleared, jsonLdJob, answerOf,
  };
});
