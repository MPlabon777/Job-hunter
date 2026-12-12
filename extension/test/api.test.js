'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { Client, ApiError, DEFAULT_SETTINGS } = require('../src/background/api.js');

function memoryStorage(initial = {}) {
  const data = { ...initial };
  return {
    data,
    async get(key) { return key in data ? { [key]: data[key] } : {}; },
    async set(items) { Object.assign(data, items); },
    async remove(key) { delete data[key]; },
  };
}

function response(status, body, headers = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (k) => headers[k.toLowerCase()] || null },
    json: async () => body,
    arrayBuffer: async () => new Uint8Array(Buffer.from(String(body))).buffer,
  };
}

function fakeFetch(routes) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url, init, body: init.body ? JSON.parse(init.body) : undefined });
    const handler = routes[`${init.method} ${new URL(url).pathname}`];
    if (!handler) return response(404, { error: { code: 'not_found', message: 'nope' } });
    return handler(init, calls);
  };
  fn.calls = calls;
  return fn;
}

const TOKENS = (n) => ({ access_token: `access-${n}`, refresh_token: `refresh-${n}`, expires_in: 900 });

test('login stores tokens and sends the bearer token on requests', async () => {
  const storage = memoryStorage();
  const fetch = fakeFetch({
    'POST /api/v1/extension/auth/login': () => response(200, TOKENS(1)),
    'GET /api/v1/auth/me': (init) => response(200, { auth: init.headers.Authorization }),
  });
  const c = new Client({ fetch, storage });
  await c.login('jane@example.com', 'pw');
  assert.equal(storage.data.session.refreshToken, 'refresh-1');
  assert.equal(storage.data.session.email, 'jane@example.com');
  assert.deepEqual(await c.me(), { auth: 'Bearer access-1' });
  assert.equal(fetch.calls[0].url, `${DEFAULT_SETTINGS.apiBase}/api/v1/extension/auth/login`);
  assert.equal(fetch.calls[0].init.credentials, 'omit');
});

test('an expired access token is refreshed once, even for concurrent requests', async () => {
  let now = 1_000_000;
  const storage = memoryStorage({ session: { email: 'j', accessToken: 'old', refreshToken: 'refresh-1',
    expiresAt: now - 1 } });
  let refreshes = 0;
  const fetch = fakeFetch({
    'POST /api/v1/extension/auth/refresh': async (init) => {
      refreshes += 1;
      assert.deepEqual(JSON.parse(init.body), { refresh_token: 'refresh-1' });
      await new Promise((r) => setTimeout(r, 5));
      return response(200, TOKENS(2));
    },
    'GET /api/v1/auth/me': (init) => response(200, { auth: init.headers.Authorization }),
  });
  const c = new Client({ fetch, storage, now: () => now });
  const [a, b] = await Promise.all([c.me(), c.me()]);
  assert.equal(refreshes, 1);
  assert.deepEqual(a, { auth: 'Bearer access-2' });
  assert.deepEqual(b, { auth: 'Bearer access-2' });
  assert.equal(storage.data.session.refreshToken, 'refresh-2');
  assert.equal(storage.data.session.email, 'j');
});

test('a 401 triggers one refresh and a retry; a failed refresh signs out', async () => {
  const storage = memoryStorage({ session: { accessToken: 'a', refreshToken: 'r', expiresAt: Infinity } });
  let meCalls = 0;
  const fetch = fakeFetch({
    'GET /api/v1/auth/me': () => { meCalls += 1; return response(401, { error: { code: 'unauthorized', message: 'expired' } }); },
    'POST /api/v1/extension/auth/refresh': () => response(401, { error: { code: 'unauthorized', message: 'Refresh token reuse detected; please sign in again' } }),
  });
  const c = new Client({ fetch, storage });
  await assert.rejects(c.me(), (err) => err instanceof ApiError && /sign in again/.test(err.message));
  assert.equal(meCalls, 1);
  assert.equal(storage.data.session, undefined);
  await assert.rejects(c.me(), (err) => err.code === 'signed_out');
});

test('error bodies become readable messages', async () => {
  const storage = memoryStorage({ session: { accessToken: 'a', refreshToken: 'r', expiresAt: Infinity } });
  const fetch = fakeFetch({
    'POST /api/v1/extension/fill-plan': () => response(409, { error: { code: 'automation_paused', message: 'Automation is paused.' } }),
    'POST /api/v1/extension/jobs/resolve': () => response(422, { detail: [{ msg: 'Field required' }] }),
  });
  const c = new Client({ fetch, storage });
  await assert.rejects(c.fillPlan({}), (e) => e.status === 409 && e.code === 'automation_paused');
  await assert.rejects(c.resolveJob({}), (e) => e.status === 422 && e.message === 'Field required');
});

test('an unreachable server gives a clear message', async () => {
  const c = new Client({ fetch: async () => { throw new TypeError('Failed to fetch'); },
    storage: memoryStorage() });
  await assert.rejects(c.login('a@b.c', 'x'), (e) => e.code === 'network' && /Is it running/.test(e.message));
});

test('downloads only document paths and returns base64', async () => {
  const storage = memoryStorage({ session: { accessToken: 'a', refreshToken: 'r', expiresAt: Infinity } });
  const id = '01a26bac-89d0-73e0-98f3-d3334a3f4612';
  const fetch = fakeFetch({
    [`GET /api/v1/resume-versions/${id}/download`]: () => response(200, 'PK-docx', { 'content-type': 'application/x-docx' }),
  });
  const c = new Client({ fetch, storage });
  const doc = await c.download(`/api/v1/resume-versions/${id}/download`);
  assert.equal(Buffer.from(doc.base64, 'base64').toString(), 'PK-docx');
  assert.equal(doc.contentType, 'application/x-docx');
  assert.throws(() => c.download('https://evil.test/steal'), /Unexpected document path/);
  assert.throws(() => c.download('/api/v1/profile'), /Unexpected document path/);
});

test('settings merge defaults and normalize URLs', async () => {
  const storage = memoryStorage();
  const c = new Client({ fetch: async () => {}, storage });
  assert.equal((await c.settings()).autoFill, true);
  const s = await c.saveSettings({ apiBase: 'https://jh.example.com/', autoFill: false });
  assert.equal(s.apiBase, 'https://jh.example.com');
  assert.equal(s.autoFill, false);
  assert.equal(s.tailor, true);
});
