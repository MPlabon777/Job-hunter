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
  let state = { jobId: null, resumeId: null, letterId: null, form: null, recorded: false };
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
    state.form = kit.findApplicationForm(document) || document.body;
    return state.form;
  }

  /** Put the panel back if the page removed it (React drops nodes it did not render). */
  function restorePanel() {
    if (panel && !panel.host.isConnected) document.documentElement.append(panel.host);
  }

  function send(type, payload) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({ type, ...payload }, (res) => {
        if (chrome.runtime.lastError) { reject(new Error(chrome.runtime.lastError.message)); return; }
        if (!res) { reject(new Error('No answer from the extension')); return; }
        if (res.ok) resolve(res.data);
        else reject(Object.assign(new Error(res.error.message), res.error));
      });
    });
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

      p.progress('Reading the job');
      const job = await send('resolveJob', { page: kit.readJob(document, location.href) });
      state.jobId = job.job_id;

      if (settings.tailor) {
        p.progress(`Preparing your resume and cover letter for ${job.title}`);
        const docs = await send('materials', { jobId: job.job_id, options: {
          useLlm: settings.useLlm, trigger } });
        state.resumeId = docs.resume ? docs.resume.id : null;
        state.letterId = docs.cover_letter ? docs.cover_letter.id : null;
      }

      p.progress('Filling the form');
      let form = currentForm();
      const fields = await kit.readComboOptions(kit.extractFields(form), form);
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
      if (how === 'button') ensurePanel().info('Recorded as applied in Job-Hunter.');
    } catch (err) {
      if (how === 'button') ensurePanel().error(err.message || String(err), false);
    }
  }

  function watchSubmit(form, settings) {
    if (!settings.recordOnSubmit || !form || form.tagName !== 'FORM' || form.__jhWatched) return;
    form.__jhWatched = true;
    // Listen only. The user's own click submits the form; this just notes that it happened.
    form.addEventListener('submit', () => { recordApplied('submit'); }, { capture: true });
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

  async function maybeStart() {
    restorePanel();
    // Same page, but the form we worked on is gone and nothing is guarding it: the page
    // re-rendered it before a fill could finish, so start again.
    const replaced = state.form && !state.form.isConnected && !running && !guardTimer;
    if (location.href === lastUrl && !replaced) return;
    const form = kit.findApplicationForm(document);
    if (!form) return;
    lastUrl = location.href;
    state = { jobId: null, resumeId: null, letterId: null, form, recorded: false };
    let status;
    try { status = await send('status'); } catch { return; }
    if (!status.signedIn) return;
    if (status.settings.dashboardUrl && location.href.startsWith(status.settings.dashboardUrl)) return;
    if (status.settings.autoFill && status.paused !== true) run('auto');
    else ensurePanel().offer(status.paused ? 'Automation is paused.' : 'This looks like a job application.');
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === 'jh:run') {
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
    timer = setTimeout(maybeStart, 600);
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  maybeStart();
})();
