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
  let state = { jobId: null, resumeId: null, letterId: null, form: null, recorded: false,
    title: null };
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
    if (k) touched.add(k);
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
      dashboard: () => send('openDashboard', { path: state.jobId ? `/jobs/${state.jobId}` : '' }),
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
      await kit.waitForSettle(document, { ignore: isPanelRecord });
      restorePanel();
      state.form = null;
      currentForm();

      if (!state.jobId) {
        const page = kit.readJob(document, location.href);
        const earlier = await earlierStep(page);
        if (earlier) {
          // A later step of an application this tab started: same job, same documents.
          Object.assign(state, { jobId: earlier.jobId, resumeId: earlier.resumeId,
            letterId: earlier.letterId, title: earlier.title });
        } else {
          p.progress('Reading the job');
          const job = await send('resolveJob', { page });
          Object.assign(state, { jobId: job.job_id, title: job.title, resumeId: null,
            letterId: null });
          if (settings.tailor) {
            p.progress(`Preparing your resume and cover letter for ${job.title}`);
            const docs = await send('materials', { jobId: job.job_id, options: {
              useLlm: settings.useLlm, trigger } });
            state.resumeId = docs.resume ? docs.resume.id : null;
            state.letterId = docs.cover_letter ? docs.cover_letter.id : null;
          }
        }
        send('tabJobSet', { job: { origin: location.origin, ref: kit.jobRefOf(location.href),
          jobId: state.jobId, resumeId: state.resumeId, letterId: state.letterId,
          title: state.title, at: Date.now() } }).catch(() => {});
      }
      const job = { job_id: state.jobId, title: state.title };

      p.progress('Filling the form');
      let form = currentForm();
      const fields = await kit.readComboOptions(kit.extractFields(form), form);
      planned = new Set(fields.map((f) => f.name));
      const plan = await send('fillPlan', { body: {
        job_id: job.job_id, page_url: location.href, fields, trigger,
        resume_version_id: state.resumeId, cover_letter_id: state.letterId,
        allow_drafts: settings.allowDrafts, general_answers: settings.generalAnswers,
      } });
      // The page may have re-rendered while the plan was being made.
      if (!form.isConnected) { form = currentForm(); kit.extractFields(form); }
      restorePanel();
      const report = await quietly(() => kit.applyAll(form, plan.values,
        { overwrite: settings.overwrite }));
      const files = await attachDocuments(form, plan.files, settings);
      kit.markForUser(form, plan.escalations);
      const needs = plan.escalations.filter((e) => e.required || e.sensitive)
        .concat(report.filter((r) => r.result === 'no_option' || r.result === 'failed')
          .map((r) => ({ name: r.name, label: r.label, required: true,
            reason: r.result === 'failed' ? 'The page did not accept the answer; set it yourself'
              : 'Your saved answer is not one of the choices' })));
      const notes = [...plan.notes];
      if (kit.hasCaptcha(document)) notes.push('This page has a CAPTCHA. Complete it yourself.');
      watchSubmit(form, settings);
      const filledNames = new Set(report.filter((r) => r.result === 'filled').map((r) => r.name));
      const general = plan.values.filter((v) => v.source === 'general_answer' &&
        filledNames.has(v.name));
      p.result({ report, files, needs, notes, general, jobId: job.job_id });
      filled = {
        values: plan.values.filter((v) => filledNames.has(v.name)),
        files: files.map((f) => f.cached), escalations: plan.escalations, settings,
      };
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
      recordApplied('submit');
    }, { capture: true });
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
      restorePanel();
      const form = currentForm();
      kit.extractFields(form); // tags fields the page just rendered
      const lost = kit.clearedValues(form, filled.values, touched);
      const lostFiles = filled.files.filter((f) => !touched.has(f.name) &&
        kit.fileCleared(form, f.name));
      if (!lost.length && !lostFiles.length) return;
      const report = await quietly(async () => {
        const r = await kit.applyAll(form, lost, { overwrite: false });
        for (const f of lostFiles) kit.attachFile(form, f.name, { ...f, overwrite: false });
        return r;
      });
      kit.markForUser(form, filled.escalations);
      watchSubmit(form, filled.settings);
      const back = report.filter((r) => r.result === 'filled').length + lostFiles.length;
      if (back && panel) panel.restored(back);
      guardUntil = Math.max(guardUntil, Date.now() + 30000);
    } catch (err) {
      console.warn('Job-Hunter: could not restore answers', err);
    } finally {
      guardBusy = false;
    }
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
    if (!worthALook()) return;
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
    if (!form) return;
    const sameApplication = state.jobId && lastUrl && !state.recorded &&
      new URL(lastUrl).origin === location.origin && !differentJob(lastUrl);
    lastUrl = location.href;
    if (!sameApplication) {
      state = { jobId: null, resumeId: null, letterId: null, form, recorded: false, title: null };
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
    return false;
  });

  // Application forms on single-page sites appear after load or after navigation.
  let timer = null;
  const observer = new MutationObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(maybeStart, 700);
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  maybeStart();
})();
