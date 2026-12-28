/*
 * Service worker: the only part of the extension that talks to the Job-Hunter API.
 * Content scripts and the popup send it messages; it answers {ok, data} or {ok, error}.
 */
/* global importScripts, JHApi, chrome */
importScripts('api.js');

const storage = {
  get: (key) => chrome.storage.local.get(key),
  set: (items) => chrome.storage.local.set(items),
  remove: (key) => chrome.storage.local.remove(key),
};
const client = new JHApi.Client({ fetch: (...args) => fetch(...args), storage });

const CONTENT_FILES = ['src/content/formkit.js', 'src/content/panel.js', 'src/content/content.js'];

async function messageActiveTab(message) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.id || !/^https?:/.test(tab.url || '')) {
    throw new JHApi.ApiError(400, 'bad_tab', 'Open a job application page first');
  }
  await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: CONTENT_FILES });
  await chrome.tabs.sendMessage(tab.id, message);
  return { tabId: tab.id };
}

const handlers = {
  async status() {
    const session = await client.session();
    const settings = await client.settings();
    let paused = null;
    if (session) {
      try { paused = (await client.automation()).automation_paused; } catch { paused = null; }
    }
    return { signedIn: !!(await client.session()), email: session && session.email, settings,
      paused };
  },
  login: (m) => client.login(m.email, m.password),
  logout: () => client.logout(),
  saveSettings: (m) => client.saveSettings(m.patch || {}),
  settings: () => client.settings(),
  resolveJob: (m) => client.resolveJob(m.page),
  materials: (m) => client.materials(m.jobId, m.options || {}),
  fillPlan: (m) => client.fillPlan(m.body),
  download: (m) => client.download(m.path),
  answers: () => client.answers(),
  saveAnswer: (m) => client.saveAnswer(m.answer),
  markApplied: (m) => client.markApplied(m.jobId, m.body || {}),
  match: (m) => client.match(m.jobId, m.options || {}),
  addSkill: (m) => client.addSkill(m.jobId, m.skill),
  saveJob: (m) => client.saveJob(m.jobId),
  savePanelAnswers: (m) => client.savePanelAnswers(m.jobId, m.answers),
  draftAnswer: (m) => client.draftAnswer(m.question, m.maxLength),
  runOnActiveTab: () => messageActiveTab({ type: 'jh:run', trigger: 'manual' }),
  matchOnActiveTab: () => messageActiveTab({ type: 'jh:match' }),
  // The application a tab is part-way through, so the next page of a multi-page form fills
  // for the same job with the same documents. Kept for the browser session only.
  tabJob: async (_m, sender) => {
    if (!sender.tab) return null;
    const key = `tab:${sender.tab.id}`;
    return (await chrome.storage.session.get(key))[key] || null;
  },
  // A submit the user made in this tab that is not recorded yet (see content.js).
  tabPendingGet: async (_m, sender) => {
    if (!sender.tab) return null;
    const key = `pending:${sender.tab.id}`;
    return (await chrome.storage.session.get(key))[key] || null;
  },
  tabPendingSet: async (m, sender) => {
    if (!sender.tab) return null;
    const key = `pending:${sender.tab.id}`;
    if (m.pending) await chrome.storage.session.set({ [key]: m.pending });
    else await chrome.storage.session.remove(key);
    return null;
  },
  tabJobSet: async (m, sender) => {
    if (!sender.tab) return null;
    const key = `tab:${sender.tab.id}`;
    if (m.job) await chrome.storage.session.set({ [key]: m.job });
    else await chrome.storage.session.remove(key);
    return null;
  },
  openDashboard: async (m) => {
    const { dashboardUrl } = await client.settings();
    await chrome.tabs.create({ url: `${dashboardUrl}${m.path || ''}` });
    return null;
  },
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const handler = msg && handlers[msg.type];
  if (!handler) return false;
  Promise.resolve()
    .then(() => handler(msg, sender || {}))
    .then((data) => sendResponse({ ok: true, data: data === undefined ? null : data }))
    .catch((err) => sendResponse({ ok: false, error: {
      status: err.status || 0, code: err.code || 'error', message: err.message || String(err) } }));
  return true; // keep the channel open for the async answer
});

chrome.tabs.onRemoved.addListener((tabId) => {
  chrome.storage.session.remove([`tab:${tabId}`, `pending:${tabId}`]).catch(() => {});
});
