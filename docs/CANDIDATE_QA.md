# v0.6 — Candidate-specific QA and regression evidence

PolyDev remains the developer/orchestrator; GQA remains the independently authenticated QA service. This release adds an **optional strict exact-commit source-review gate** for GitHub PRs and independent local commit-to-commit regression execution. It does not make the current GQA browser runner capable of testing arbitrary feature-branch deployments.

## 1. Install or upgrade PolyDev

Extract the v0.6 ZIP, activate a Python 3.11+ virtual environment and run `python -m pip install -e ".[agent]"`. Existing local-only and GitHub delivery commands retain their v0.5 interfaces. Configure scoped GitHub credentials and the GQA account environment variables as described in [GITHUB.md](GITHUB.md) and [GQA_INTEGRATION.md](GQA_INTEGRATION.md). Prefer a dedicated QA-role account rather than an administrator. Keep GQA on loopback.

## 2. Enable exact-commit reviews in GQA (optional, requires testing)

The GQA code-review handler on `main` resolves the repository default branch. Use `integrations/gqa/apply_exact_commit.py` to apply the opt-in compatibility patch. The patch targets `apps/api/code_review.go` at Git blob `21fe28245b566c6abf7f481aeaa0623bea81956d`. [View the GQA source](https://github.com/khoryik96-creator/GQA/blob/222d5db416e29a40e17b7747f5a79ce8c7591e97/apps/api/code_review.go)

The patch applied to a disposable GQA checkout at `222d5db4`. On Go 1.27.4, `go test -mod=readonly -count=1 ./...` and `go vet -mod=readonly ./...` passed. A smoke test retrieved the exact PolyDev commit `833b706` and a required test file from public GitHub. An authenticated review still requires a patched GQA installation, a QA account, a configured model provider, and a project linked to an open PolyDev PR.

On a clean local GQA clone, create a new branch. Install Go (including gofmt), then run the patcher from PolyDev:

```powershell
cd C:\path\to\GQA
git switch -c polydev/exact-commit-review
cd C:\path\to\PolyDev_v0.6
python integrations/gqa/apply_exact_commit.py C:\path\to\GQA
# Review the displayed diff, then explicitly apply it:
python integrations/gqa/apply_exact_commit.py C:\path\to\GQA --apply
cd C:\path\to\GQA\apps\api
go test ./...
go vet ./...
```

If the source revision differs, the patcher stops without writing. Review the patch on its own branch and run full GQA CI and local Docker integration tests before deploying it to the local GQA installation. No database migration, permission relaxation, Docker broker access or change to the original GitHub repository is included. Preserve the existing database and secrets; never use `docker compose down -v` for an upgrade.

The patch extends the existing `POST /api/projects/{id}/code-reviews` request with optional `commit_sha` (40 lowercase hex) and `required_paths` (up to 80 distinct paths). It resolves the exact commit in the configured public repository, reads that commit's tree, rejects truncated candidate trees, and prioritizes required paths, including reviewable test files. Existing default-branch callers remain supported. GQA's existing file/byte budgets and evidence validation remain in force. Private repositories, unsupported file types, removed files and changes beyond limits are not automatically approved.

## 3. Review a published draft PR

After `polydev github develop ... --approve-branch --approve-publish ...` produces a draft PR, use its exact SHA and PR number. The GQA project must point at the same GitHub repo.

```powershell
polydev github qa-review OWNER/REPO 42 --base main --sha EXACT_40_HEX_SHA --gqa-project PROJECT_UUID --approve --wait-seconds 120
```

Starting a review can incur provider charges and send public source code to GQA's configured model provider. The existing GQA account must have QA or owner permissions. No implicit model review is started by the merge command. If a review is still running, retain the returned `review_id` and read it later:

```powershell
polydev github qa-review OWNER/REPO 42 --base main --sha EXACT_40_HEX_SHA --gqa-project PROJECT_UUID --review-id REVIEW_UUID --wait-seconds 120
```

The gate independently obtains the PR's file inventory and verifies head SHA, base SHA, repo, project and review identity. Every added/modified path must appear in `files_reviewed`. A removed/renamed path, incomplete or malformed review, medium/high/critical finding, coverage gap, or discarded model finding blocks the strict gate. Skipped unrelated repository files are reported and do not by themselves invalidate candidate coverage. The gate reports suspected findings and suggested tests; those are not confirmed bugs. An old GQA server may ignore the new fields and review its default branch instead; any resulting wrong-commit review is rejected. A completed exact SHA review is reusable even without the patch if it already covers the same candidate and all changed paths.

## 4. Compare checks on exact commits

Use a clean trusted local repository with both commits present. Select known test/build checks supported by PolyDev. The command requires a base ancestor of the candidate and makes two temporary detached Git worktrees. It never changes the current branch. Dependencies must already be available for the selected project; it does not install them. The worktrees are source isolation only, **not a sandbox**. Test code can access the host and network. Use disposable trusted repositories only.

```powershell
polydev qa compare-checks C:\path\to\REPO --base-sha BASE_SHA --sha CANDIDATE_SHA --check go-test --check go-vet --allow-exec
```

For a new Python `unittest` regression file, run the exact candidate test bytes on both revisions. Only a new regular `tests/test_*.py` file is supported, not replacement of an existing test. The original repo is left unchanged:

```powershell
polydev qa compare-checks C:\path\to\REPO --base-sha BASE_SHA --sha CANDIDATE_SHA --check python-unittest --regression-test tests/test_bug.py --allow-exec
```

Inspect both outputs. `base_failed_candidate_passed` is an observed red/green result; a base import error or missing dependency is not proof of the intended bug. `candidate_check_regression`, `both_failed` and `inconclusive` are non-success results. For Go and TypeScript/JavaScript, the generic comparison runs the chosen named checks separately on each revision; identical single-test overlays are Python-only. Generation of tests remains in the existing developer workflow and QA suggestions, not automatic conversion of every GQA finding into executable tests. Comparison reports are not signed attestations and are not a remote merge requirement.

## 5. Opt in to the strict GQA merge gate

After local checks, independent specialist review, candidate-specific GQA source review, remote CI and human review, mark the PR ready for review using GitHub. Use the same exact commit and review ID:

```powershell
polydev github merge OWNER/REPO 42 --base main --sha EXACT_40_HEX_SHA --require-check test --gqa-project PROJECT_UUID --gqa-review-id REVIEW_UUID --approve-merge
```

The CLI rereads GQA evidence and PR scope. The merge gate remains opt-in; omitting both GQA flags uses the original v0.5 path. Enforce required checks, up-to-date branches and approval rules in GitHub itself if mandatory across all clients. The CLI does not create a server-enforced required check, approve the PR, or override repository protections. It does not attest the post-merge tree or protect against a base change in the final API-call race; GitHub branch protection is necessary.

## Remaining limitations

Open work includes authenticated GQA end-to-end tests, remote CI repair, private repository reviews, mobile and staging browser execution, and sandboxed local tests. Treat source review findings as leads for investigation. Use a reviewed PR for fixes and rerun the exact-commit review after each new commit.
