# Phase 4 report: AI agents and the Central Orchestrator

## What was implemented

| Agent / part | Module | What it does |
|---|---|---|
| LLM provider | `app/llm/provider.py` | One interface with typed structured output (`responses.parse`). `DisabledProvider` when no key, `FakeProvider` for tests. Every agent falls back to its rule-based path on `LLMUnavailable`. |
| Candidate profile | `app/agents/common/profile.py` | Typed snapshot of **verified** facts only (skills with the fact that proves them, jobs, bullets, years with overlaps merged). The only input any generator reads. |
| Job Filtering agent | `app/agents/filtering/agent.py`, `app/services/matching.py` | Hard filters (title, location, work mode, salary, exclusions, sponsorship) decided by rules; weighted score (skills 30, experience 25, responsibilities 20, education 10, location 10, industry 5, user-configurable); skill equivalences (Playwright evidences "Test Automation"); a missing skill is reported as "not evidenced", never "lacking". Optional LLM review may add equivalences **only when it cites a verified fact ID**; uncited claims are dropped. Capped at 20 LLM reviews per run. |
| Research agent | `app/agents/research/agent.py` | Splits the posting into responsibilities, required and preferred; matched vs not-evidenced skills; legitimacy flags (pay-to-apply, chat-app interviews, SSN requests, stale or closed postings); official apply URL and ATS detection. Company facts are limited to the posting and the employer's board. |
| Resume agent | `app/agents/resume/agent.py` | Selects and orders verified facts for the job, cites a fact ID on every line, renders DOCX, stores a new `ResumeVersion` draft. The original upload is never changed. Optional LLM rephrasing goes through `documents/validator.py`; a rewrite that adds a number, skill or years claim is discarded and the original wording is kept. |
| Cover Letter agent | `app/agents/cover_letter/agent.py` | Rule-based letter from the job's skills and the user's most relevant verified bullets. LLM letter is validated the same way and must cite verified facts; otherwise the rule-based letter is used. User edits are saved as new versions. |
| Applications service | `app/services/applications.py` | One application per user and job (DB constraint + idempotency key), a closed transition map (only the submission step can produce `applied`), append-only events, an atomic row lock with expiry. |
| Central Orchestrator | `app/agents/orchestrator/graph.py` | LangGraph `guard → filter → research → resume → cover_letter → document_approval`. State checkpointed in PostgreSQL per application thread; the approval step is a LangGraph `interrupt`, resumed by the user's decision from any process. Holds the application lock for the whole run, re-checks the pause switch at every node, halts on hard-filter failure or a score below the user's minimum (unless the user forces it). **It contains no submission step.** |
| Discovery → scoring | `app/agents/orchestrator/discovery_flow.py` | Scheduled and manual searches now score every new matching job automatically. |
| Agent activity | `app/agents/base.py` | Every agent run records an `agent_runs` row (status, tokens, error) and human-readable `agent_logs`. |

### New API endpoints (all under `/api/v1`, all per-user via RLS)

- `GET|POST /jobs/{id}/match`: latest score with criteria and explanation; re-score
- `GET|POST /jobs/{id}/analysis`
- `POST /jobs/{id}/resume-versions`, `GET /resume-versions[?job_id]`, `GET /resume-versions/{id}`, `POST /resume-versions/{id}/decision`, `GET /resume-versions/{id}/download`
- `POST /jobs/{id}/cover-letters`, `GET /cover-letters[?job_id]`, `GET /cover-letters/{id}`, `POST /cover-letters/{id}/edits`, `POST /cover-letters/{id}/decision`, `GET /cover-letters/{id}/download`
- `POST /jobs/{id}/applications`: run the orchestrated pipeline (inline in dev, Celery task `prepare_application` otherwise)
- `GET /applications`, `GET /applications/{id}` (events and approvals), `POST /applications/{id}/documents/decision`, `PATCH /applications/{id}/status` (outcomes the user reports, including "I applied by hand")
- `GET /agent-runs[?agent]`, `GET /agent-runs/{id}` (with logs)

## Architecture decisions

- **Rules decide, the LLM advises.** Hard filters and the score arithmetic are deterministic; the LLM can only contribute cited evidence and a bounded responsibilities judgement (blended 50/50 with the rule-based value).
- **Truthfulness is enforced in code, not by prompt.** The validator compares generated text with the cited facts; failures fall back to verified wording. Documents also refuse to cite any fact that is not verified.
- **Graph state holds IDs only.** Checkpoints contain IDs, scores and step names, never resume text or contact details. Checkpoint tables are created by the schema owner (`python -m app.agents.orchestrator.checkpoint`, run by the compose `migrate` service).
- **Re-running a pipeline** reuses the application row, supersedes any pending approval, and starts a fresh workflow thread, all under the lock.
- In research-only mode (the default) approving documents leaves the application at `materials_prepared`; in assisted or autonomous mode it reaches `ready_to_submit`. Nothing can move it further until Phase 6.

## Tests performed

`pytest`: **80 passed** (62 from earlier phases + 18 new). `ruff` and `mypy` clean.

New tests cover:
- automatic scoring after search, ordering by score, explanation and criteria present, equivalence handling
- LLM equivalences without a valid verified-fact citation are ignored
- research section extraction and skill matching
- resume versions cite only verified facts, keep verified wording, rank relevant bullets first, never modify the original upload, and keep every version
- LLM rewrites that add numbers or skills are discarded while faithful rephrases are kept
- generators refuse to run without verified facts
- cover letters: invented claims fall back to the rule-based letter; valid letters are kept; edits create new versions; decisions are final
- orchestrator: full run to the approval interrupt, approval in research-only and assisted modes, rejection then regeneration, superseded approvals, pause and minimum-score halts with user override, a locked application is left alone, cross-user isolation, manual status tracking and the system-only statuses
- unit tests for the validator, year arithmetic and the transition map

Also checked by hand (not committed, contains personal data): the user's real resume was parsed, all facts verified, the mock search run and the top job taken through the pipeline. All 7 mock QA jobs scored 81–97, the pipeline stopped at approval, and the resume version cited 53 verified facts.

## Known limitations

- The LLM paths were tested with a fake provider only. No OpenAI key is configured here, and the default model name `gpt-6.2-sol` in `.env.example` should be checked against your account before use.
- Scores on the mock jobs are high for this profile because every mock job is a QA role; weights may need tuning against real postings.
- The Celery `prepare_application` task is a thin wrapper over the tested orchestrator function and was not run against a live worker in this phase.
- Company research uses only the posting and the employer board; no external enrichment yet.
- Agent runs started by the orchestrator do not yet carry the workflow thread ID.

## Remaining tasks

Phase 5 dashboard, Phase 6 Playwright submission engine (mock ATS first), Phase 7 scheduled end-to-end automation, notifications and recovery, Phase 8 hardening and deployment docs.

## Running

Same as Phase 3 (`docker compose up --build`). The `migrate` service now also creates the LangGraph checkpoint tables. Set `OPENAI_API_KEY` to enable the LLM paths; without it every agent uses its rule-based path.
