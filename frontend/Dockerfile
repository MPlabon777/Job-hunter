FROM node:22-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
# Rewrites are fixed at build time: the API address the server proxies /api to.
ARG API_URL=http://api:8000
ENV API_URL=$API_URL
# How long the server waits for proxied API calls (milliseconds); also fixed at build time.
ARG WEB_PROXY_TIMEOUT_MS=180000
ENV WEB_PROXY_TIMEOUT_MS=$WEB_PROXY_TIMEOUT_MS
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
RUN useradd --create-home --uid 1001 web
COPY --from=build --chown=web /app/.next/standalone ./
COPY --from=build --chown=web /app/.next/static ./.next/static
USER web
EXPOSE 3000
CMD ["node", "server.js"]
