# Integration contract — PolyDev ↔ GQA

## Source and compatibility

Adapter written against GQA `main` documentation/API inspected on 23 November 2026:
- https://github.com/khoryik96-creator/GQA/blob/main/apps/api/main.go
- https://github.com/khoryik96-creator/GQA/blob/main/apps/api/auth.go
- https://github.com/khoryik96-creator/GQA/blob/main/apps/api/quality.go
- https://github.com/khoryik96-creator/GQA/blob/main/docs/AI_CODE_REVIEW.md

Endpoints used:
- `GET /healthz` (unauthenticated)
- `POST /api/auth/login` with `email` and `password` (session cookie)
- `GET /api/projects`
- `GET /api/projects/{uuid}/quality`
- `GET /api/projects/{uuid}/plans`
- Optional, **explicit only**: `POST /api/projects/{uuid}/plans` with `{ "prompt": "...", "environment": "local" }`
- `GET /api/projects/{uuid}/code-reviews`
- `GET /api/projects/{uuid}/code-reviews/{uuid}`
- Optional, **explicit only**: `POST /api/projects/{uuid}/code-reviews` with `{ "focus": "..." }`

Requesting code review incurs model-provider usage and GQA only reviews a bounded sample of a **public** GitHub repository (configured for that GQA project). Reviews are asynchronous and findings remain **suspected** until reproduced. The only other state-changing endpoint exposed is explicitly approved QA plan creation; active test execution is not exposed.

## Trust boundary

1. GQA URL must be explicit loopback HTTP host and port. Redirects and configured outbound proxies are refused.
2. Authentication uses GQA's own cookie-session mechanism. No session tokens or passwords are persisted to disk by PolyDev.
3. HTTP writes require GQA's allowed `Origin` header plus GQA project-role authorization. Only explicitly approved `qa start-review` and `qa start-plan` send writes after login.
4. Model-side functions only receive compact read-only quality/review summaries, not GQA credentials or a shell command capability.
5. Historical GQA quality may reflect demo fixtures, a stale commit, or a truncated 200-run window. The gate never approves a release or treats an AI review as a reproduced bug.
6. GQA's browser execution system, Docker broker, PostgreSQL, permissions, and image build are unchanged.

## Standalone GQA vs PolyDev

This is **service integration**, not Git history merge. The two systems remain independently upgradable. The adapter will require revision if GQA changes its API contract. No GQA source was edited by this package.

## Next compatible improvement

Add a signed, immutable source commit/test-environment attestation so a QA run can be tied to the **exact** PolyDev change. Currently GQA's regression history alone does not establish that relationship; therefore it is advisory, not a release gate.

### QA planning (non-executing)

PolyDev also supports:
- `GET /api/projects/{uuid}/plans` through `polydev qa plans PROJECT_UUID`
- Explicit `POST /api/projects/{uuid}/plans` through `polydev qa start-plan PROJECT_UUID "Write test strategy for the login flow" --environment local --approve`

This stores a proposed GQA plan (possibly model-assisted, depending on GQA settings), but **does not run it**. PolyDev intentionally does not expose GQA's active `POST /runs` or privileged browser runner until target restrictions and approval/attestation can be enforced end-to-end.

## v0.6 exact-commit option

The historical evidence path remains unchanged. The separate [candidate QA integration](CANDIDATE_QA.md) can inspect a published PR commit after an optional version-matched GQA patch. It does not execute GQA browser tests against the candidate.
