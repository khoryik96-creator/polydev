# PolyDev roadmap

## v0.6 baseline

The uploaded v0.6 source passed 93 Python tests locally and in GitHub Actions. The baseline audit hardened merge evidence, Git diff previews, local state and rollback, and empty test-run handling. The compatibility patch passed Go tests and vet against GQA commit `222d5db4`, and the patched fetcher retrieved a required source file from an exact public GitHub commit. [Candidate QA guide](CANDIDATE_QA.md)

The outstanding integration check is an authenticated exact-commit review against a patched GQA service with its own database, QA account and configured model provider. Branch policy and trusted required checks belong in GitHub. The local merge gate checks the observed head, base and CI state before submitting a merge request. [GitHub delivery guide](GITHUB.md)

## Upcoming milestones

| Version | Scope | Verification |
| --- | --- | --- |
| v0.7 | Local Go, TypeScript and Python symbol search, static dependency resolution, transitive change impact, and opt-in syntax caching are implemented. Call graphs, API and schema discovery, and model context retrieval remain open. | Mixed-language fixtures cover import resolution and change impact. Cache tests cover same-size source edits and dependency changes from updated module manifests. |
| v0.8 | Versioned, project-isolated memory with relevance ranking, stale entry handling and recovery from interrupted operations. | Verify legacy notes, concurrent edits, workspace isolation and recovery. |
| v0.9 | Provider adapters, model routing, usage and cost reporting, spending limits and failure recovery. | Run provider contract tests and authorized live checks. Verify retry and cost controls under failures. |
| v1.0 | An engineering dashboard with independent QA evidence, approval controls, resumable jobs and isolated execution. | Run end-to-end Linux and Windows workflows with resource limits, audit records and rollback. |

Remote CI diagnosis, merge conflict handling, dependency scanning and real Go and TypeScript project checks remain open. Add private-repository and browser QA support after verifying the current public-repository review flow.
