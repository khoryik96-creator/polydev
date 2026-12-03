# Changelog

## Unreleased

- Add local symbol and static import search in Python, Go, TypeScript and TSX with optional Go and TypeScript parsers.
- Resolve static imports to indexed files, report transitive change impact, and reuse unchanged syntax metadata with an opt-in local cache.
- Refresh CI and confirm the PR base and head immediately before an approved merge.
- Keep the dedicated GitHub API token out of Git subprocesses and excluded paths out of model-visible diffs.
- Preserve executable permissions during rollback and validate local state before using it.
- Reject oversized memory and history writes before replacing existing state.
- Report empty Python test runs as insufficient evidence for verification and regression comparison.
- Use the same canonical regression test bytes in both worktrees with Windows line endings.
- Check the Python suite on Linux and Windows with read-only GitHub Actions permissions.
- Compiled and tested the GQA exact-commit patch and verified public GitHub source retrieval.

## v0.6.0 — Candidate-specific QA

- Exact PR commit, base and changed-path scope validation; opt-in GQA review and merge gate.
- Reject stale, incomplete, uncovered or material finding evidence; no release approval claims.
- Local fixed checks on exact commits in disposable worktrees; identical new Python regression test overlay.
- Version-guarded optional GQA source patch for commit pinning and required-path prioritization; Go integration not compiled or live-tested.
- See docs/CANDIDATE_QA.md.

## v0.5.0 — GitHub delivery

- Optional feature branch creation from a clean remote-matched base; bounded v0.4 development and review workflow retained.
- Exact candidate digest, staged bytes and commit-tree verification before explicitly authorized compare-and-create feature push and draft PR.
- Separate exact-SHA CI status and bounded polling, including legacy status contexts.
- Explicit human-approved SHA-guarded merge; conflicts, stale SHA, missing/ambiguous/non-success CI and draft state block.
- Fifteen new offline delivery and CI tests. Real Git local/bare repository tests; mocked GitHub API.
- No remote CI log repair, automatic conflict resolution, deployment, live GitHub verification or fresh GQA execution.

## v0.4.0 — Specialist engineering workflow (2026-11-25)

- Opt-in `develop --team`: read-only principal architect produces structured plan, acceptance criteria and risks before code changes.
- Task/path-based routing selects security, database, backend, frontend, performance, DevOps and mandatory local QA reviews. New roles are added monotonically as changed paths emerge.
- Each selected reviewer uses a separate, read-only model conversation; all must pass after fixed checks and the principal review. Rejections inform bounded repair.
- Offline `team` preview and configurable specialist count cap; insufficient cap blocks rather than silently skipping reviews.
- Historical GQA integration unchanged; no fresh GQA tests, GitHub mutation, parallel agents or isolated execution.
- See [team guide](docs/TEAM.md) for limitations and usage.

## v0.3.0 — Bounded development and repair (2026-11-24)

- New `develop` command with clean Git preflight, explicit permissions, baseline checks, bounded repair rounds and separate read-only model review.
- Check outcomes, changed paths, candidate digest and historical GQA assessment in machine-readable reports; all verdicts deny automatic release approval.
- Detect changes to the Git index/HEAD or visible candidate during checks/review; freeze recognized existing tests and verification configuration; preserve edits for manual recovery.
- Check GQA project identity against the local GitHub origin. Existing GQA evidence remains historical; fresh candidate testing is not implemented.
- Fresh Python bytecode cache per command and uncached Go test runs; preserve existing file permissions on writes. Python unittest zero-test results do not pass the workflow gate.
- Added 14 workflow tests, including real local Python test failure/repair and simulated model/GQA responses. No live provider, Windows, GQA deployment, Go or TypeScript project integration test claimed.

## v0.2.0 — PolyDev + GQA service integration (2026-11-23)

- Added loopback-only, session-authenticated GQA HTTP client for health, projects, historical QA quality, plans, reviews, and individual review findings.
- Added explicitly approved GQA QA planning and code-review requests; GQA active test execution is intentionally not exposed.
- Added `polydev verify` for opt-in local named checks plus historical GQA evidence with conservative verdicts.
- Added small project memory with user-managed notes and safeguards against obvious secret strings.
- Added automatic local source-write snapshots, history and checksum-guarded manual rollback.
- Added optional compact GQA quality/review tool calls to the development agent.
- Improved scanner filtering of common credential-like files, restricted check environments, and `python-unittest` test discovery.
- Added integration tests against a local fake GQA API and rollback/QA gating unit tests.
- Updated architecture, security, and Windows setup documentation.

**Not implemented:** live GQA worker invocation, automatic GitHub PRs/merges, true multi-agent execution, live LLM API integration test, or production release authorization.
