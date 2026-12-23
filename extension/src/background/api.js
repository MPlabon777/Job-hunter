/*
 * Job-Hunter API client for the extension's service worker.
 *
 * Holds the signed-in session (a short-lived access token and a rotating refresh token in
 * chrome.storage.local), refreshes it when needed, and turns error responses into
 * ApiError with the backend's message. `fetch` and `storage` are injected so the client is
 * testable in Node.
 */
(function (root, factory) {
  const lib = factory();
  if (typeof module === 'object' && module.exports) module.exports = lib;
  else root.JHApi = lib;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DEFAULT_SETTINGS = Object.freeze({
    apiBase: 'http://localhost:8000',
    dashboardUrl: 'http://localhost:3000',
    autoFill: true, // fill application forms as soon as they are detected
    tailor: true, // generate (or reuse) a tailored resume and cover letter for each job
    allowDrafts: true, // attach tailored documents before they are approved in the dashboard
    matchOnJobPages: true, // offer "Check my match" on job postings (nothing is sent until clicked)
    generalAnswers: true, // answer "why us", salary, start date and similar with general answers
    useLlm: true, // let the backend use the LLM for rewriting (validated against facts)
    recordOnSubmit: true, // record the application when the user submits the form
    overwrite: false, // replace values already in the form
  });

  class ApiError extends Error {
    constructor(status, code, message) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
      this.code = code;
    }
  }

  function bytesToBase64(buf) {
    const bytes = new Uint8Array(buf);
    let bin = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  class Client {
    /**
     * @param {{fetch: Function, storage: {get: Function, set: Function, remove: Function},
     *          now?: () => number}} deps
     */
    constructor(deps) {
      this.fetch = deps.fetch;
      this.storage = deps.storage;
      this.now = deps.now || (() => Date.now());
      this.refreshing = null;
    }

    async settings() {
      const { settings } = await this.storage.get('settings');
      return { ...DEFAULT_SETTINGS, ...(settings || {}) };
    }

    async saveSettings(patch) {
      const next = { ...(await this.settings()), ...patch };
      next.apiBase = String(next.apiBase || DEFAULT_SETTINGS.apiBase).replace(/\/+$/, '');
      next.dashboardUrl = String(next.dashboardUrl || DEFAULT_SETTINGS.dashboardUrl)
        .replace(/\/+$/, '');
      await this.storage.set({ settings: next });
      return next;
    }

    async session() {
      const { session } = await this.storage.get('session');
      return session || null;
    }

    async signedIn() {
      return !!(await this.session());
    }

    async _raw(path, { method = 'GET', body, token } = {}) {
      const { apiBase } = await this.settings();
      const headers = {};
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      if (token) headers.Authorization = `Bearer ${token}`;
      let res;
      try {
        res = await this.fetch(`${apiBase}${path}`, {
          method, headers, body: body === undefined ? undefined : JSON.stringify(body),
          credentials: 'omit',
        });
      } catch (err) {
        throw new ApiError(0, 'network', `Cannot reach Job-Hunter at ${apiBase}. Is it running?`);
      }
      return res;
    }

    static async errorFrom(res) {
      let code = 'error';
      let message = `Request failed (${res.status})`;
      try {
        const data = await res.json();
        if (data && data.error) { code = data.error.code || code; message = data.error.message || message; }
        else if (data && data.detail) {
          message = Array.isArray(data.detail)
            ? data.detail.map((d) => d.msg).join('; ') : String(data.detail);
        }
      } catch { /* not JSON */ }
      return new ApiError(res.status, code, message);
    }

    async _store(tokens, email) {
      const prev = await this.session();
      await this.storage.set({ session: {
        email: email || (prev && prev.email) || null,
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
        expiresAt: this.now() + (tokens.expires_in - 30) * 1000,
      } });
    }

    async login(email, password) {
      const res = await this._raw('/api/v1/extension/auth/login', {
        method: 'POST', body: { email, password } });
      if (!res.ok) throw await Client.errorFrom(res);
      await this._store(await res.json(), email);
      return { email };
    }

    async logout() {
      const s = await this.session();
      await this.storage.remove('session');
      if (s && s.refreshToken) {
        try {
          await this._raw('/api/v1/extension/auth/logout', {
            method: 'POST', body: { refresh_token: s.refreshToken } });
        } catch { /* signed out locally either way */ }
      }
    }

    /** One refresh at a time: concurrent callers share it (a reused token revokes them all). */
    async _refresh() {
      if (!this.refreshing) {
        this.refreshing = (async () => {
          const s = await this.session();
          if (!s || !s.refreshToken) throw new ApiError(401, 'signed_out', 'Sign in to Job-Hunter');
          const res = await this._raw('/api/v1/extension/auth/refresh', {
            method: 'POST', body: { refresh_token: s.refreshToken } });
          if (!res.ok) {
            if (res.status === 401) await this.storage.remove('session');
            throw await Client.errorFrom(res);
          }
          await this._store(await res.json());
        })().finally(() => { this.refreshing = null; });
      }
      return this.refreshing;
    }

    async _token() {
      const s = await this.session();
      if (!s) throw new ApiError(401, 'signed_out', 'Sign in to Job-Hunter');
      if (s.expiresAt <= this.now()) {
        await this._refresh();
        return (await this.session()).accessToken;
      }
      return s.accessToken;
    }

    /** An authenticated request; on 401 the token is refreshed once and the call retried. */
    async request(path, { method = 'GET', body, binary = false } = {}) {
      let res = await this._raw(path, { method, body, token: await this._token() });
      if (res.status === 401) {
        await this._refresh();
        res = await this._raw(path, { method, body, token: await this._token() });
      }
      if (!res.ok) throw await Client.errorFrom(res);
      if (binary) {
        return {
          base64: bytesToBase64(await res.arrayBuffer()),
          contentType: res.headers.get('content-type') || 'application/octet-stream',
        };
      }
      if (res.status === 204) return null;
      return res.json();
    }

    me() { return this.request('/api/v1/auth/me'); }

    automation() { return this.request('/api/v1/automation'); }

    resolveJob(page) {
      return this.request('/api/v1/extension/jobs/resolve', { method: 'POST', body: page });
    }

    materials(jobId, { useLlm, regenerate = false, trigger }) {
      return this.request(`/api/v1/extension/jobs/${encodeURIComponent(jobId)}/materials`, {
        method: 'POST', body: { use_llm: useLlm, regenerate, trigger } });
    }

    fillPlan(body) {
      return this.request('/api/v1/extension/fill-plan', { method: 'POST', body });
    }

    match(jobId, { refresh = false, trigger }) {
      return this.request(`/api/v1/extension/jobs/${encodeURIComponent(jobId)}/match`, {
        method: 'POST', body: { refresh, trigger } });
    }

    /** Add a skill the user says they have to their verified facts; returns the new match. */
    addSkill(jobId, skill) {
      return this.request(`/api/v1/extension/jobs/${encodeURIComponent(jobId)}/skills`, {
        method: 'POST', body: { skill } });
    }

    saveJob(jobId) {
      return this.request(`/api/v1/extension/jobs/${encodeURIComponent(jobId)}/save`, {
        method: 'POST' });
    }

    /** Save answers the user gave in the panel, so no later form asks them again. */
    savePanelAnswers(jobId, answers) {
      return this.request('/api/v1/extension/answers', {
        method: 'POST', body: { job_id: jobId, answers } });
    }

    draftAnswer(question, maxLength) {
      return this.request('/api/v1/extension/draft-answer', {
        method: 'POST', body: { question, max_length: maxLength || null } });
    }

    answers() { return this.request('/api/v1/profile/answers'); }

    /** Save one answer the user typed (in the popup), as their own confirmed answer. */
    saveAnswer(answer) {
      return this.request('/api/v1/profile/answers', { method: 'PUT', body: answer });
    }

    markApplied(jobId, body) {
      return this.request(`/api/v1/extension/jobs/${encodeURIComponent(jobId)}/applied`, {
        method: 'POST', body });
    }

    /** Download a document by the API path the backend gave for it. */
    download(path) {
      if (!/^\/api\/v1\/(resume-versions|cover-letters)\/[0-9a-f-]{36}\/download$/.test(path)) {
        throw new ApiError(400, 'bad_path', 'Unexpected document path');
      }
      return this.request(path, { binary: true });
    }
  }

  return { Client, ApiError, DEFAULT_SETTINGS, bytesToBase64 };
});
