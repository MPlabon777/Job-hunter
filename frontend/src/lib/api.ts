// Thin API client. The access token lives only in memory; the refresh token is an httpOnly
// cookie the browser sends to /api/v1/auth. A 401 triggers one refresh and one retry.

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onUnauthorized: (() => void) | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
}
export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn;
}

const BASE = "/api/v1";

export async function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const r = await fetch(`${BASE}/auth/refresh`, { method: "POST", credentials: "same-origin" });
        if (!r.ok) {
          accessToken = null;
          return false;
        }
        accessToken = (await r.json()).access_token;
        return true;
      } catch {
        return false;
      } finally {
        setTimeout(() => (refreshing = null), 0);
      }
    })();
  }
  return refreshing;
}

export function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object") {
    const b = body as Record<string, unknown>;
    const err = b.error as Record<string, unknown> | undefined;
    if (err && typeof err.message === "string") return err.message;
    if (typeof b.detail === "string") return b.detail;
    if (Array.isArray(b.detail) && b.detail[0] && typeof b.detail[0] === "object") {
      const d = b.detail[0] as { msg?: string; loc?: unknown[] };
      return [d.loc?.slice(1).join("."), d.msg].filter(Boolean).join(": ");
    }
  }
  return fallback;
}

type Options = { method?: string; body?: unknown; form?: FormData; raw?: boolean };

export async function api<T>(path: string, opts: Options = {}, retry = true): Promise<T> {
  const headers: Record<string, string> = {};
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const r = await fetch(`${BASE}${path}`, {
    method: opts.method ?? (body ? "POST" : "GET"), headers, body, credentials: "same-origin",
  });
  if (r.status === 401 && retry && !path.startsWith("/auth/")) {
    if (await refreshSession()) return api<T>(path, opts, false);
    onUnauthorized?.();
  }
  if (!r.ok) {
    let parsed: unknown = null;
    try { parsed = await r.json(); } catch { /* not JSON */ }
    const code = (parsed as { error?: { code?: string } } | null)?.error?.code;
    throw new ApiError(r.status, errorMessage(parsed, `Request failed (${r.status})`), code);
  }
  if (opts.raw) return (await r.blob()) as T;
  if (r.status === 204) return undefined as T;
  return (await r.json()) as T;
}

export async function download(path: string, filename: string): Promise<void> {
  const blob = await api<Blob>(path, { raw: true });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
