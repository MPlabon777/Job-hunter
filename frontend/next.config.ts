import type { NextConfig } from "next";

// The browser talks only to this origin; /api is proxied to FastAPI. That keeps the
// refresh-token cookie first-party (httpOnly, path /api/v1/auth) and avoids CORS.
const apiUrl = process.env.API_URL ?? "http://localhost:8000";
// Preparing an application or filling an employer form runs inside the API request and can
// take longer than the proxy's 30 s default (much longer with a slowed, visible demo browser).
const proxyTimeout = Number(process.env.WEB_PROXY_TIMEOUT_MS ?? 180_000);

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  experimental: { proxyTimeout },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
        ],
      },
    ];
  },
};

export default config;
