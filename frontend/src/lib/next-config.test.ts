import { afterEach, describe, expect, it, vi } from "vitest";

describe("next.config", () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

  it("gives proxied API calls three minutes by default", async () => {
    const config = (await import("../../next.config")).default;
    expect(config.experimental?.proxyTimeout).toBe(180_000);
  });

  it("takes the proxy timeout from WEB_PROXY_TIMEOUT_MS", async () => {
    vi.stubEnv("WEB_PROXY_TIMEOUT_MS", "600000");
    const config = (await import("../../next.config")).default;
    expect(config.experimental?.proxyTimeout).toBe(600_000);
  });
});
