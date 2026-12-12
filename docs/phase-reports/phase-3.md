# Phase 3 report: job discovery

## What was implemented
- `JobSourceAdapter` contract and `NormalizedJob` model (`app/sources/base.py`); adding a source is one class plus a line in `registry.py`.
- Adapters: Greenhouse Job Board API, Lever Postings API, Adzuna search API, and a mock source of 10 fictional jobs whose apply links point at the mock application site.
- Polite HTTP client: per-source rate limit, retries only on 429/5xx with backoff and `Retry-After`, never on 401/403, honest user agent.
- Normalization: HTML to text, remote/hybrid/on-site, employment type, explicit salary ranges only, skill extraction from a fixed taxonomy (a skill counts only if written in the posting), experience requirement, posting date.
- Deduplication: exact by `(source, source_job_id)`; across sources by company + title + location key confirmed by description containment (aggregator snippets are truncated). The employer's own feed is kept as the canonical record and others link to it.
- Closure: a job missing from a board that was read completely is marked closed.
- Relevance for a user: related-title expansion (e.g. SDET adds Software Engineer in Test, QA Automation Engineer), excluded companies, freshness window. Every skipped job is counted by reason in the run summary.
- Per-user company watchlist with row-level security, a starter list of 40 companies (board tokens verified on first read; 404 marks a board invalid).
- API: `POST /searches`, `GET /searches[/{id}]`, `GET /jobs` (filters, sort by posted/discovered/score, freshness band, Adzuna attribution), `GET /jobs/{id}` with duplicate links, `PATCH /jobs/{id}/state`, `POST /companies/{id}/exclude`, watchlist CRUD and seed.
- Celery worker and beat (discovery for every active user every 45 minutes; paused users skipped), added to Docker Compose.

## Tests
62 tests pass (18 new): adapter parsing from recorded responses, retry and no-retry rules, normalization, title expansion, discovery end to end with the mock source, idempotent re-runs, closure, cross-source dedup in both arrival orders, invalid boards, exclusions, user isolation, worker task body and pause skip. `ruff` and `mypy` clean.

## Known limitations
- Live Greenhouse, Lever and Adzuna calls were not made: this build environment blocks those hosts. Adapters are tested against recorded responses that follow the documented formats; the first live run happens on your machine.
- The starter watchlist tokens are unverified until the first live run.
- Adzuna needs your free app ID and key in `.env`.
