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
    if (panel && panel.host.isConnected) return panel;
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
        done.push({ label: f.label, filename: f.document.filename, status: f.document.status });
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
      const form = kit.findApplicationForm(document) || document.body;
      state.form = form;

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
      const fields = await kit.readComboOptions(kit.extractFields(form), form);
      const plan = await send('fillPlan', { body: {
        job_id: job.job_id, page_url: location.href, fields, trigger,
        resume_version_id: state.resumeId, cover_letter_id: state.letterId,
        allow_drafts: settings.allowDrafts, general_answers: settings.generalAnswers,
      } });
      const report = await kit.applyAll(form, plan.values, { overwrite: settings.overwrite });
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

  async function maybeStart() {
    if (location.href === lastUrl) return;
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
