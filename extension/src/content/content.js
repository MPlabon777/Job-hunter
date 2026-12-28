/*
 * Content script: finds the application form on the page and, when it is allowed to, fills
 * it from the user's verified profile and attaches a tailored resume and cover letter.
 *
 * It never submits. When the user submits the form themselves, the application can be
 * recorded in Job-Hunter so tracking and duplicate warnings stay accurate.
 */
/* global chrome, JHFormKit, JHPanel */
(function () {
  'use strict';
  if (window.__jobHunterLoaded) return;
  window.__jobHunterLoaded = true;

  const kit = JHFormKit;
  let panel = null;
  let running = false;
  let lastUrl = null;
  // docs: a promise while the tailored documents are being made, else null. docsError: why
  // they could not be made. match: the job's match card.
  const newState = (form) => ({ jobId: null, resumeId: null, letterId: null, form: form || null,
    recorded: false, title: null, docs: null, docsError: null, match: null, addedSkills: [] });
  let state = newState();
  // The job of a posting the user checked their match on. Kept apart from state, which is about
  // an application being filled.
  let viewed = null;
  // Names of the fields already given a plan on this page. A field that appears later (the
  // next step of a multi-step form, or a follow-up question) gets one too.
  let planned = new Set();
  let autoOn = false;
  // After a fill, the answers and documents given to the page, so they can be put back if
  // the page re-renders and clears them (see guard below).
  let filled = null;
  // Fields the user changed themselves (trusted events). Their values are never restored.
  const touched = new Set();
  const GUARD_MS = 90000;
  const GUARD_POLL_MS = 1000;

  document.addEventListener('input', noteUser, true);
  document.addEventListener('change', noteUser, true);
  // Events the extension's own fill causes. A script's click() on a checkbox or radio makes
  // the browser fire a trusted change event, so isTrusted alone cannot tell them apart.
  let filling = 0;
  async function quietly(fn) {
    filling += 1;
    try { return await fn(); } finally { filling -= 1; }
  }
  function noteUser(e) {
    if (filling || !e.isTrusted || !e.target || !e.target.getAttribute) return;
    const k = e.target.getAttribute(kit.KEY_ATTR);
    if (!k) return;
    touched.add(k);
    if (panel && e.type === 'change') panel.typed(k, kit.answerOf(document, k));
  }

  const isPanelRecord = (r) => [...r.addedNodes, ...r.removedNodes].length > 0 &&
    [...r.addedNodes, ...r.removedNodes].every((n) => n.id === 'job-hunter-panel');

  /** The application form as it is now: pages that hydrate late swap the node for a new one. */
  function currentForm() {
    if (state.form && state.form.isConnected) return state.form;
    state.form = kit.findApplicationForm(document,
      { continuing: !!state.jobId || continuing === true }) ||
      document.body;
    return state.form;
  }

  /** Put the panel back if the page removed it (React drops nodes it did not render). */
  function restorePanel() {
    if (panel && !panel.host.isConnected) document.documentElement.append(panel.host);
  }

  function sendOnce(type, payload) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({ type, ...payload }, (res) => {
        if (chrome.runtime.lastError) {
          reject(Object.assign(new Error(chrome.runtime.lastError.message), { transient: true }));
          return;
        }
        if (!res) { reject(Object.assign(new Error('No answer from the extension'), { transient: true })); return; }
        if (res.ok) resolve(res.data);
        else reject(Object.assign(new Error(res.error.message), res.error));
      });
    });
  }

  // A sleeping service worker, a dropped connection or a busy server is worth another try;
  // a refusal (signed out, paused, bad request) is not.
  const RETRY_STATUS = new Set([0, 429, 502, 503, 504]);
  async function send(type, payload, attempts = 3) {
    for (let i = 1; ; i += 1) {
      try {
        return await sendOnce(type, payload);
      } catch (err) {
        const retry = err.transient || (RETRY_STATUS.has(err.status) && err.code !== 'automation_paused');
        if (!retry || i >= attempts) throw err;
        await new Promise((r) => setTimeout(r, 800 * i));
      }
    }
  }

  function ensurePanel() {
    if (panel) { restorePanel(); return panel; }
    panel = new JHPanel({
      run: () => run('manual'),
      markApplied: () => recordApplied('button'),
      dashboard: () => send('openDashboard', { path: jobId() ? `/jobs/${jobId()}` : '' }),
      checkMatch,
      saveJob: () => matchAction(async () => {
        await send('saveJob', { jobId: jobId() });
        return { ...currentMatch(), saved: true };
      }),
      addSkill: (skill) => matchAction(async () => {
        const m = await send('addSkill', { jobId: jobId(), skill });
        return { ...m, added: [...(currentMatch().added || []), skill] };
      }),
      rebuild,
      answer: answerFromPanel,
      draft: async (n) => {
        try {
          return await send('draftAnswer', { question: n.label, maxLength: n.field.max_length });
        } catch (err) { return { text: null, reason: err.message }; }
      },
      focus: (name) => {
        const target = document.querySelector(`[${kit.KEY_ATTR}="${CSS.escape(name)}"]`);
        if (target) {
          target.scrollIntoView({ block: 'center', behavior: 'smooth' });
          target.focus(); // the panel collapses itself if it covers the field
        }
      },
      onClose: () => { panel = null; },
    });
    return panel;
  }

  async function attachDocuments(form, files, settings) {
    const done = [];
    for (const f of files) {
      const doc = await send('download', { path: f.document.download_path });
      const result = kit.attachFile(form, f.name, {
        base64: doc.base64, contentType: doc.contentType, filename: f.document.filename,
        overwrite: settings.overwrite,
      });
      if (result === 'attached') {
        done.push({ label: f.label, filename: f.document.filename, status: f.document.status,
          cached: { name: f.name, base64: doc.base64, contentType: doc.contentType,
            filename: f.document.filename } });
      }
    }
    return done;
  }

  // ---- the match card ---------------------------------------------------------------------

  const jobId = () => state.jobId || (viewed && viewed.jobId) || null;
  const currentMatch = () => (state.jobId ? state.match : viewed && viewed.match) || {};

  function showMatch(owner, m) {
    owner.match = m;
    if (panel && (owner === state || (owner === viewed && !state.jobId))) panel.match(m);
  }

  /** Load the match beside the filling. It is an extra: a failure never gets in the way. */
  function loadMatch(trigger) {
    const owner = state;
    if (owner.match) { showMatch(owner, owner.match); return; }
    send('match', { jobId: owner.jobId, options: { trigger } })
      .then((m) => showMatch(owner, m)).catch(() => {});
  }

  /** Save the job or add a skill, then show the match card as it now is. */
  async function matchAction(fn) {
    const owner = state.jobId ? state : viewed;
    try { showMatch(owner, await fn()); } catch (err) {
      if (panel) panel.matchError(err.message || String(err));
    }
  }

  /** On a job posting, after the user asked for it: read the job and show how well it fits. */
  async function checkMatch() {
    const p = ensurePanel();
    p.progress('Checking your match');
    try {
      const job = await send('resolveJob', { page: kit.readJob(document, location.href) });
      viewed = { jobId: job.job_id, title: job.title, match: null };
      showMatch(viewed, await send('match', { jobId: job.job_id, options: { trigger: 'manual' } }));
      p.info(job.submitted_at ? 'You already applied to this job.'
        : 'When you open the application form, it is filled for this job.');
    } catch (err) {
      p.error(err.message || String(err), false);
    }
  }

  /** Make the resume and cover letter again, now that skills were added, and swap them in. */
  async function rebuild() {
    const owner = state.jobId ? state : viewed;
    if (running || !owner) return;
    running = true;
    try {
      const { settings } = await send('status');
      ensurePanel().progress('Updating your resume and cover letter');
      const docs = await send('materials', { jobId: owner.jobId, options: {
        useLlm: settings.useLlm, regenerate: true, trigger: 'manual' } }, 1);
      owner.match = { ...owner.match, added: [] };
      showMatch(owner, owner.match);
      if (owner !== state) { panel.info('Your resume for this job is updated.'); return; }
      Object.assign(state, { resumeId: docs.resume ? docs.resume.id : state.resumeId,
        letterId: docs.cover_letter ? docs.cover_letter.id : state.letterId });
      saveTabJob();
      const form = currentForm();
      const fields = kit.extractFields(form).filter((f) => f.kind === 'file');
      const plan = await planFor(fields, settings, 'manual', false);
      // The user asked for the new version, so it replaces the one attached before.
      const files = await attachDocuments(form, plan.files, { ...settings, overwrite: true });
      if (filled) {
        filled.files = files.map((f) => f.cached).concat(filled.files.filter((old) =>
          !files.some((f) => f.cached.name === old.name)));
      }
      panel.info(files.length ? 'The updated documents are attached. Review them before you submit.'
        : 'Your resume for this job is updated.');
    } catch (err) {
      ensurePanel().error(err.message || String(err), false);
    } finally {
      running = false;
    }
  }

  // ---- answers given in the panel ---------------------------------------------------------

  let needsShown = []; // the questions listed in the panel, with their fields

  /** Put the user's answers on the page and save them, so no later form asks again. */
  async function answerFromPanel(items) {
    const form = currentForm();
    kit.extractFields(form);
    const values = items.map((x) => {
      const n = needsShown.find((q) => q.name === x.name);
      return { name: x.name, label: n.label, kind: n.field.kind, value: x.value,
        sensitive: !!n.sensitive };
    });
    const report = await quietly(() => kit.applyAll(form, values, { overwrite: true }));
    const placed = new Set(report.filter((r) => r.result === 'filled').map((r) => r.name));
    for (const v of values) {
      if (!placed.has(v.name)) continue;
      const el = document.querySelector(`[${kit.KEY_ATTR}="${CSS.escape(v.name)}"]`);
      const mark = el && el.closest('[data-jh-needs-you]');
      if (mark) {
        mark.style.outline = '';
        mark.removeAttribute('data-jh-needs-you');
        mark.removeAttribute('title');
      }
    }
    if (filled) {
      filled.values = filled.values.filter((v) => !placed.has(v.name))
        .concat(values.filter((v) => placed.has(v.name)));
      filled.escalations = filled.escalations.filter((e) => !placed.has(e.name));
    }
    try {
      const saved = await send('savePanelAnswers', { jobId: state.jobId,
        answers: values.map((v) => {
          const n = needsShown.find((q) => q.name === v.name);
          return { question: n.label, kind: n.field.kind, options: n.field.options, answer: v.value };
        }) });
      return { items: values.map((v, i) => ({ name: v.name, ok: true,
        message: `${placed.has(v.name) ? 'Filled' : 'Set it on the page yourself'}. Remembered for ` +
          `${saved[i].covers ? `every form that asks: ${saved[i].covers}` : 'this question on every form.'}` })) };
    } catch (err) {
      return { items: [], error: `${placed.size ? 'Filled, but not remembered' : 'Not saved'}: ${err.message}` };
    }
  }

  /**
   * The job this tab is already applying to, if this page is a later step of it: same site,
   * started within the hour, and not a different job's id or title.
   */
  async function earlierStep(page) {
    let saved = null;
    try { saved = await send('tabJob', {}); } catch { return null; }
    if (!saved || saved.origin !== location.origin || Date.now() - saved.at > 3600000) return null;
    const ref = kit.jobRefOf(location.href);
    if (ref && saved.ref && ref !== saved.ref) return null;
    if (ref && saved.ref && ref === saved.ref) return saved;
    const ldTitle = document.querySelector('script[type="application/ld+json"]') ? page.title : null;
    if (ldTitle && saved.title && ldTitle.toLowerCase() !== saved.title.toLowerCase()) return null;
    return saved;
  }

  function saveTabJob() {
    send('tabJobSet', { job: { origin: location.origin, ref: kit.jobRefOf(location.href),
      jobId: state.jobId, resumeId: state.resumeId, letterId: state.letterId,
      title: state.title, at: Date.now() } }).catch(() => {});
  }

  async function startJob(p) {
    const page = kit.readJob(document, location.href);
    const earlier = await earlierStep(page);
    if (earlier) {
      // A later step of an application this tab started: same job, same documents.
      Object.assign(state, { jobId: earlier.jobId, resumeId: earlier.resumeId,
        letterId: earlier.letterId, title: earlier.title });
    } else {
      p.progress('Reading the job');
      const job = await send('resolveJob', { page });
      Object.assign(state, { jobId: job.job_id, title: job.title, resumeId: null, letterId: null });
    }
    saveTabJob();
  }

  /** Make (or find) this job's tailored documents in the background. */
  function startDocuments(settings, trigger) {
    const owner = state;
    owner.docsError = null;
    owner.docs = send('materials', { jobId: owner.jobId, options: {
      useLlm: settings.useLlm, trigger } }).then((docs) => {
      owner.resumeId = docs.resume ? docs.resume.id : null;
      owner.letterId = docs.cover_letter ? docs.cover_letter.id : null;
      owner.docsError = (docs.problems || []).join(' ') || null;
      if (owner === state) saveTabJob();
    }).catch((err) => { owner.docsError = err.message || String(err); })
      .finally(() => { owner.docs = null; });
  }

  const planFor = (fields, settings, trigger, pending) => send('fillPlan', { body: {
    job_id: state.jobId, page_url: location.href, fields, trigger,
    resume_version_id: state.resumeId, cover_letter_id: state.letterId,
    allow_drafts: settings.allowDrafts, general_answers: settings.generalAnswers,
    documents_pending: pending,
  } });

  /** Fill these fields and remember what was filled, so the guard can put it back. */
  async function fillFields(fields, settings, trigger, pending) {
    const plan = await planFor(fields, settings, trigger, pending);
    // The page may have re-rendered while the plan was being made.
    const form = currentForm();
    kit.extractFields(form);
    restorePanel();
    const report = await quietly(() => kit.applyAll(form, plan.values,
      { overwrite: settings.overwrite }));
    const files = await attachDocuments(form, plan.files, settings);
    kit.markForUser(form, plan.escalations);
    const names = new Set(report.filter((r) => r.result === 'filled').map((r) => r.name));
    filled = filled || { values: [], files: [], escalations: [], settings };
    filled.values.push(...plan.values.filter((v) => names.has(v.name)));
    filled.files.push(...files.map((f) => f.cached));
    filled.escalations.push(...plan.escalations);
    const drafts = plan.values.filter((v) => v.source === 'drafted_answer' && names.has(v.name));
    kit.markDraft(form, drafts.map((d) => d.name));
    return { plan, report, files, drafts,
      general: plan.values.filter((v) => v.source === 'general_answer' && names.has(v.name)) };
  }

  const EDITABLE = new Set(['text', 'email', 'tel', 'url', 'number', 'date', 'textarea', 'select',
    'radio', 'checkbox']);

  /** What is left for the user, and whether each question can be answered in the panel. */
  function leftForUser(passes, fields) {
    const list = [];
    for (const { plan, report } of passes) {
      for (const e of plan.escalations) if (e.required || e.sensitive) list.push({ ...e });
      for (const r of report) {
        if (r.result === 'no_option') {
          list.push({ name: r.name, label: r.label, required: true,
            sensitive: !!(plan.values.find((v) => v.name === r.name) || {}).sensitive,
            reason: 'Your saved answer is not one of the choices' });
        } else if (r.result === 'failed') {
          list.push({ name: r.name, label: r.label, required: true, always_ask: true,
            reason: 'The page did not accept the answer; set it yourself' });
        }
      }
    }
    const order = new Map(fields.map((f, i) => [f.name, i]));
    list.sort((a, b) => order.get(a.name) - order.get(b.name));
    return list.map((n) => {
      const field = fields.find((f) => f.name === n.name);
      const choice = field && ['select', 'radio'].includes(field.kind);
      return { ...n, field, editable: !!field && !n.always_ask && EDITABLE.has(field.kind) &&
        clean(field.label).length >= 3 && (!choice || field.options.length > 0) };
    });
  }

  const clean = (s) => String(s || '').trim();

  async function run(trigger) {
    if (running) return;
    running = true;
    const p = ensurePanel();
    try {
      const status = await send('status');
      if (!status.signedIn) {
        p.error('Sign in from the Job-Hunter toolbar button first.', false);
        return;
      }
      const settings = status.settings;
      stopGuard();
      p.progress('Waiting for the page to finish loading');
      // A later step appears on a page that has already loaded, so a short pause is enough.
      await kit.waitForSettle(document, { ignore: isPanelRecord,
        quietMs: state.jobId ? 500 : 1200 });
      restorePanel();
      state.form = null;
      currentForm();
      if (!state.jobId) await startJob(p);
      // Documents that exist already are reused, so asking again on a later step is cheap.
      if (settings.tailor && !state.resumeId && !state.docs) startDocuments(settings, trigger);
      loadMatch(trigger);

      p.progress('Filling the form');
      const form = currentForm();
      const fields = await quietly(() => kit.readComboOptions(kit.extractFields(form), form));
      planned = new Set(fields.map((f) => f.name));
      // Everything but the documents goes in now; tailoring them can take a while.
      const passes = [await fillFields(fields, settings, trigger, !!state.docs)];
      watchSubmit(currentForm(), settings);
      const waiting = new Set(passes[0].plan.waiting || []);
      if (waiting.size) {
        const n = passes[0].report.filter((r) => r.result === 'filled').length;
        p.progress(`Filled ${n} field${n === 1 ? '' : 's'}. Preparing your resume and cover letter ` +
          `for ${state.title}`);
        await state.docs;
        await restoreLost();
        passes.push(await fillFields(fields.filter((f) => waiting.has(f.name)), settings, trigger,
          false));
        watchSubmit(currentForm(), settings);
      }

      const all = (key) => passes.flatMap((x) => x[key]);
      needsShown = leftForUser(passes, fields);
      const notes = [...new Set(passes.flatMap((x) => x.plan.notes))]
        .filter((n) => !/^Answered \d+ common question/.test(n));
      const general = all('general');
      const drafts = all('drafts');
      if (general.length) notes.push('Read the general answers above before you submit.');
      if (state.docsError) notes.push(`Your documents could not all be prepared. ${state.docsError}`);
      if (kit.hasCaptcha(document)) notes.push('This page has a CAPTCHA. Complete it yourself.');
      p.result({ report: all('report'), files: all('files'), needs: needsShown, notes, general,
        drafts, jobId: state.jobId });
      startGuard();
    } catch (err) {
      if (err.code === 'not_found' || err.status === 404) {
        // The job or document behind this tab's application is gone: start over next time.
        state.jobId = null;
        send('tabJobSet', { job: null }).catch(() => {});
      }
      if (err.code === 'automation_paused') {
        p.offer('Automation is paused, so nothing was filled automatically.');
      } else {
        p.error(err.message || String(err));
      }
    } finally {
      running = false;
    }
  }

  async function recordApplied(how) {
    if (!state.jobId || state.recorded) return;
    try {
      await send('markApplied', { jobId: state.jobId, body: {
        page_url: location.href, resume_version_id: state.resumeId,
        cover_letter_id: state.letterId,
        note: how === 'submit' ? 'Recorded when the form was submitted' : null,
      } });
      state.recorded = true;
      send('tabJobSet', { job: null }).catch(() => {});
      if (how === 'button') ensurePanel().info('Recorded as applied in Job-Hunter.');
    } catch (err) {
      if (how === 'button') ensurePanel().error(err.message || String(err), false);
    }
  }

  function watchSubmit(form, settings) {
    if (!settings.recordOnSubmit || !form || form.tagName !== 'FORM' || form.__jhWatched) return;
    form.__jhWatched = true;
    // Listen only. The user's own click submits the form; this just notes that it happened.
    // Multi-step forms submit on "Next" too; only a final button counts as applying.
    form.addEventListener('submit', (e) => {
      const b = e.submitter;
      const text = b ? `${b.textContent || ''} ${b.value || ''} ${b.getAttribute('aria-label') || ''}` : '';
      if (/\b(next|continue|save|back|previous)\b/i.test(text) && !/\b(submit|apply)\b/i.test(text)) return;
      notePendingSubmit();
    }, { capture: true });
  }

  // ---- after the user's submit: record it only once the site has taken it ---------------
  //
  // Some sites answer a submit with "We couldn't process your request. Please access the
  // application from a different browser": then nothing was sent, and recording it as
  // applied would be wrong. The submit is noted as pending (kept for the tab, so it survives
  // the page changing) and recorded a few seconds later, or on the next page, unless the
  // site refused it.

  const PENDING_MS = 120000;
  let pendingTimer = null;

  function notePendingSubmit() {
    if (!state.jobId || state.recorded) return;
    const pending = { jobId: state.jobId, resumeId: state.resumeId, letterId: state.letterId,
      url: location.href, at: Date.now() };
    send('tabPendingSet', { pending }).catch(() => {});
    clearTimeout(pendingTimer);
    pendingTimer = setTimeout(() => settlePending(pending), 6000);
  }

  /** Record a pending submit, or drop it if the page shows the site refused it. */
  async function settlePending(pending) {
    if (!pending || Date.now() - pending.at > PENDING_MS) {
      send('tabPendingSet', { pending: null }).catch(() => {});
      return;
    }
    const refused = kit.refusalIn(document.body ? document.body.innerText || document.body.textContent : '');
    send('tabPendingSet', { pending: null }).catch(() => {});
    if (refused) {
      state.recorded = false;
      ensurePanel().error('The site did not accept the application. It said: “' + refused +
        '” Nothing was recorded as applied. Try submitting again in a moment, or in a fresh ' +
        'Chrome window; if it keeps happening, apply on the company\'s own site.', false);
      return;
    }
    Object.assign(state, { jobId: pending.jobId, resumeId: pending.resumeId,
      letterId: pending.letterId });
    await recordApplied('submit');
  }

  // A submit noted on the previous page of this tab: settle it once this page has loaded.
  async function checkPending() {
    let pending = null;
    try { pending = await send('tabPendingGet', {}); } catch { return; }
    if (!pending || pending.url === location.href && pendingTimer) return;
    await kit.waitForSettle(document, { quietMs: 800, maxMs: 6000 });
    await settlePending(pending);
  }

  // ---- guard: put answers back when the page clears them --------------------------------
  //
  // Some job boards (Greenhouse's newer boards among them) hydrate or re-render the form
  // seconds after it appears, which swaps every field for an empty one. For a while after a
  // fill, check the form and refill only fields that are empty again, never ones the user
  // changed. Files are re-attached from the copy already downloaded.

  let guardTimer = null;
  let guardUntil = 0;
  let guardBusy = false;

  function startGuard() {
    guardUntil = Date.now() + GUARD_MS;
    clearInterval(guardTimer);
    guardTimer = setInterval(checkGuard, GUARD_POLL_MS);
  }

  function stopGuard() {
    clearInterval(guardTimer);
    guardTimer = null;
    filled = null;
  }

  async function checkGuard() {
    if (!filled || guardBusy || running) return;
    if (Date.now() > guardUntil || state.recorded) { stopGuard(); return; }
    guardBusy = true;
    try {
      const back = await restoreLost();
      if (back && panel) panel.restored(back);
      if (back) guardUntil = Math.max(guardUntil, Date.now() + 30000);
    } catch (err) {
      console.warn('Job-Hunter: could not restore answers', err);
    } finally {
      guardBusy = false;
    }
  }

  /** Put back answers and documents the page has cleared. Returns how many. */
  async function restoreLost() {
    restorePanel();
    if (!filled) return 0;
    const form = currentForm();
    kit.extractFields(form); // tags fields the page just rendered
    const lost = kit.clearedValues(form, filled.values, touched);
    const lostFiles = filled.files.filter((f) => !touched.has(f.name) &&
      kit.fileCleared(form, f.name));
    if (!lost.length && !lostFiles.length) return 0;
    const report = await quietly(async () => {
      const r = await kit.applyAll(form, lost, { overwrite: false });
      for (const f of lostFiles) kit.attachFile(form, f.name, { ...f, overwrite: false });
      return r;
    });
    kit.markForUser(form, filled.escalations);
    watchSubmit(form, filled.settings);
    return report.filter((x) => x.result === 'filled').length + lostFiles.length;
  }

  // Cheap test run on every page change, before the real look: a page with fewer than two
  // fillable controls is not an application form.
  function worthALook() {
    return document.querySelectorAll('input:not([type="hidden"]), select, textarea').length >= 2;
  }

  let continuing = null; // whether this tab is part-way through an application (asked once)

  async function maybeStart() {
    restorePanel();
    if (running) return;
    if (!worthALook()) { offerMatch(); return; }
    // Same address: a fill already happened here. New fields (the next step of a form that
    // stays on one address, or a follow-up question) get filled on their own.
    const replaced = state.form && !state.form.isConnected && !guardTimer;
    if (location.href === lastUrl && !replaced) { if (state.jobId) checkNewFields(); return; }
    if (continuing === null) {
      try {
        const saved = await send('tabJob', {});
        continuing = !!(saved && saved.origin === location.origin &&
          Date.now() - saved.at < 3600000);
      } catch { continuing = false; }
    }
    const form = kit.findApplicationForm(document, { continuing: continuing || !!state.jobId });
    if (!form) { offerMatch(); return; }
    const sameApplication = state.jobId && lastUrl && !state.recorded &&
      new URL(lastUrl).origin === location.origin && !differentJob(lastUrl);
    lastUrl = location.href;
    if (!sameApplication) {
      state = newState(form);
      if (panel) panel.matchEl.replaceChildren();
    } else {
      state.form = form; // the next step of the same application, on a new address
    }
    planned = new Set();
    let status;
    try { status = await send('status'); } catch { return; }
    if (!status.signedIn) return;
    if (status.settings.dashboardUrl && location.href.startsWith(status.settings.dashboardUrl)) return;
    autoOn = !!status.settings.autoFill && status.paused !== true;
    if (autoOn) run('auto');
    else ensurePanel().offer(status.paused ? 'Automation is paused.' : 'This looks like a job application.');
  }

  // Job sites whose terms rule out browser extensions reading their pages. The toolbar button
  // still works anywhere, because that is the user acting on one page.
  const NO_OFFER = /(^|\.)(linkedin|indeed|ziprecruiter|glassdoor)\.[a-z.]+$/i;
  let offeredUrl = null;

  /** On a job posting with no form, offer to check the match. Sends nothing until clicked. */
  async function offerMatch() {
    if (window !== window.top || location.href === offeredUrl || state.jobId) return;
    if (NO_OFFER.test(location.hostname) || !kit.jsonLdJob(document)) return;
    if (offeredUrl && panel) panel.close(); // it was about the posting before this one
    offeredUrl = location.href;
    let status;
    try { status = await send('status'); } catch { return; }
    if (!status.signedIn || !status.settings.matchOnJobPages || running || state.jobId) return;
    if (status.settings.dashboardUrl && location.href.startsWith(status.settings.dashboardUrl)) return;
    viewed = null;
    const p = ensurePanel();
    p.matchEl.replaceChildren();
    p.offerMatch();
  }

  /** Whether this address names another job than the earlier one (by id, or by title). */
  function differentJob(earlierUrl) {
    const a = kit.jobRefOf(earlierUrl);
    const b = kit.jobRefOf(location.href);
    if (a && b) return a !== b;
    if (!document.querySelector('script[type="application/ld+json"]')) return false;
    const t = kit.readJob(document, location.href).title;
    return !!(t && state.title && t.toLowerCase() !== state.title.toLowerCase());
  }

  /** Fill fields that appeared after the last fill, if filling on its own is on. */
  function checkNewFields() {
    if (!autoOn || running || state.recorded) return;
    const form = currentForm();
    if (!form || form === document.body && !kit.findApplicationForm(document, { continuing: true })) return;
    const fresh = kit.extractFields(form).filter((f) => !planned.has(f.name));
    if (fresh.length) run('auto');
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === 'jh:run') {
      // The message reaches every frame of the tab; only the page itself and frames that hold
      // an application form (such as an embedded job board) answer it.
      if (window !== window.top && !kit.findApplicationForm(document, { continuing: true })) {
        return false;
      }
      lastUrl = location.href;
      run(msg.trigger || 'manual');
      sendResponse({ ok: true });
    }
    if (msg && msg.type === 'jh:match' && window === window.top) {
      checkMatch();
      sendResponse({ ok: true });
    }
    return false;
  });

  // Application forms on single-page sites appear after load or after navigation.
  let timer = null;
  const observer = new MutationObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(maybeStart, 700);
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  if (window === window.top) checkPending();
  maybeStart();
})();
