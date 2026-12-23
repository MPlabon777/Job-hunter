/* Toolbar popup: sign in, settings, and "fill this page now". */
/* global chrome */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);

  function send(type, payload) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({ type, ...payload }, (res) => {
        if (chrome.runtime.lastError) { reject(new Error(chrome.runtime.lastError.message)); return; }
        if (res && res.ok) resolve(res.data);
        else reject(new Error(res ? res.error.message : 'No answer from the extension'));
      });
    });
  }

  function say(text, isError) {
    $('message').textContent = text || '';
    $('message').className = isError ? 'err' : '';
  }

  /** The server may be anywhere the user runs it; ask for access to that origin only. */
  async function ensureOrigin(url) {
    const origin = `${new URL(url).origin}/*`;
    if (await chrome.permissions.contains({ origins: [origin] })) return true;
    return chrome.permissions.request({ origins: [origin] });
  }

  const QUESTIONS = {
    gender: 'What is your gender?',
    race_ethnicity: 'What is your race or ethnicity?',
    veteran_status: 'What is your veteran status?',
    disability_status: 'Do you have a disability?',
  };

  async function loadAnswers() {
    const saved = await send('answers');
    for (const input of document.querySelectorAll('[data-answer]')) {
      const a = saved.find((x) => x.question_key === input.dataset.answer);
      input.value = a ? a.answer : '';
    }
  }

  async function render() {
    const s = await send('status');
    $('signed-out').hidden = s.signedIn;
    $('signed-in').hidden = !s.signedIn;
    $('api-base').value = s.settings.apiBase;
    if (!s.signedIn) return;
    $('who').textContent = s.email || 'your account';
    $('paused').hidden = s.paused !== true;
    for (const input of document.querySelectorAll('[data-setting]')) {
      const v = s.settings[input.dataset.setting];
      if (input.type === 'checkbox') input.checked = !!v; else input.value = v || '';
    }
    await loadAnswers().catch(() => {});
  }

  $('login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    say('Signing in…');
    try {
      const apiBase = $('api-base').value.trim();
      if (!(await ensureOrigin(apiBase))) { say('Access to the server was not granted.', true); return; }
      await send('saveSettings', { patch: { apiBase } });
      await send('login', { email: $('email').value.trim(), password: $('password').value });
      $('password').value = '';
      say('Signed in.');
      await render();
    } catch (err) { say(err.message, true); }
  });

  for (const input of document.querySelectorAll('[data-setting]')) {
    input.addEventListener('change', async () => {
      const value = input.type === 'checkbox' ? input.checked : input.value.trim();
      try {
        await send('saveSettings', { patch: { [input.dataset.setting]: value } });
        say('Saved.');
      } catch (err) { say(err.message, true); }
    });
  }

  $('save-answers').addEventListener('click', async () => {
    say('Saving…');
    try {
      let n = 0;
      for (const input of document.querySelectorAll('[data-answer]')) {
        const answer = input.value.trim();
        if (!answer) continue;
        await send('saveAnswer', { answer: {
          question_key: input.dataset.answer, question_text: QUESTIONS[input.dataset.answer],
          answer, sensitive: true, reuse_allowed: true } });
        n += 1;
      }
      say(`Saved ${n} answer${n === 1 ? '' : 's'}.`);
    } catch (err) { say(err.message, true); }
  });

  $('fill-now').addEventListener('click', async () => {
    say('Filling…');
    try { await send('runOnActiveTab'); window.close(); } catch (err) { say(err.message, true); }
  });
  $('match-now').addEventListener('click', async () => {
    say('Checking…');
    try { await send('matchOnActiveTab'); window.close(); } catch (err) { say(err.message, true); }
  });
  $('open-dashboard').addEventListener('click', () => send('openDashboard', {}));
  $('logout').addEventListener('click', async () => {
    await send('logout');
    say('Signed out.');
    await render();
  });

  render().catch((err) => say(err.message, true));
})();
