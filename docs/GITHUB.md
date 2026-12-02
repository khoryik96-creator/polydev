# PolyDev v0.5 — GitHub delivery & CI

The optional `github` CLI wraps the existing v0.4 development workflow. It creates a fresh feature branch from an up-to-date local base, develops and verifies changes, and optionally commits, pushes and creates a **draft** pull request. CI inspection and merging are separate operations. It does not deploy, change branch rules or approve reviews.

## Prerequisites

- Python 3.11+, Git, trusted local clone of the GitHub repository; install with `python -m pip install -e ".[agent]"`.
- Configure the OpenAI model and API key as in the main README. Go, TypeScript and Python remain equally prioritized.
- Set a separate `POLYDEV_GITHUB_TOKEN` environment variable for a least-privileged, repository-scoped fine-grained GitHub token (metadata read, checks read, commit statuses read, pull requests read/write; contents write for merge). Do not paste credentials into command arguments, repository notes or code. Git push uses your already configured Git credential manager or SSH key, separately from the REST token. Prefer a non-admin identity without branch-rule bypass permissions.
- GitHub branch rules must enforce independent human review, trusted required check sources, up-to-date branches and any deployment protections. Configure GitHub Actions so feature branch pushes/PRs cannot deploy production or access production secrets. Publishing may trigger CI and costs. Use trusted repositories and a disposable development environment; tests and Git hooks can execute code. This is not a sandbox.
- Check out the base branch, pull any updates, start clean, and ensure `.polydev/` is ignored. Do not use a working directory that someone else is concurrently modifying. The v0.5 delivery implementation requires a SHA-1 Git repository and matching raw staged bytes; checkout normalization/clean filters (including Windows CRLF) may block publishing. Review the repository's line-ending policy rather than disabling safeguards.

## 1. Develop on a new local branch

PowerShell example (replace the placeholders with your actual clone, repo, model, checks and task):

```powershell
polydev github develop 'C:\Projects\sample' 'Fix API validation' --repository owner/sample --base main --title 'Fix API validation' --model $env:OPENAI_MODEL --check python-unittest --team --approve-branch --approve-writes --allow-exec --share-context
```

Without `--approve-publish`, verified changes remain uncommitted on the new `polydev/` branch. An interrupted or failed development also retains changes for inspection. No automatic reset or branch deletion is performed. Add `--gqa-project UUID` to consult historical GQA evidence; this is not a test of the candidate.

## 2. Develop and publish a draft PR

Start on a clean, up-to-date base again. To authorize the full branch/commit/push/draft-PR sequence in one operation, append `--approve-publish` to the command above. Do not run it again from the dirty feature branch. A successful JSON report includes `branch`, `commit_sha`, `pr_number`, `pr_url`, `status: draft_pr_created` and the development report. Save the candidate SHA. The GitHub API token is removed from the environment while the development loop executes; other local credentials and Git configuration are still accessible to trusted local code. Git subprocesses do not receive that dedicated token.

Publishing requires the in-process `candidate_verified` result, matching original HEAD, matching candidate digest, exact changed paths and the corresponding staged bytes. A normal Git commit is made, its tree and parent are checked, and the remote base is rechecked before the feature branch is pushed. The push uses an empty expected-ref lease (compare-and-create) so an existing branch cannot be overwritten. Existing Git hooks remain enabled; pre-push hooks are trusted code. No branch is auto-deleted. GitHub PR creation is a separate, non-transactional step: if the push succeeds but the API fails, inspect the branch and create the draft PR manually rather than rerunning blindly. If a network operation times out, confirm remote state even when `published` is false.

## 3. Inspect CI for the exact PR head

```powershell
polydev github status owner/sample 7 --base main --sha <40-character-candidate-sha> --require-check test --require-check security --wait-seconds 120
```

Replace `test` and `security` with the actual required check-run/status names shown in GitHub. Repeat `--require-check` for each required name. The status command reads GitHub's check runs and combined legacy statuses for the supplied SHA and verifies the PR still points to that SHA. Polling is optional, limited to 900 seconds (network requests may extend the wall time). It returns explicit check states and blockers. Missing, ambiguous, failed, skipped, neutral or incomplete evidence blocks the gate; optional unsuccessful checks block as well. Results over 100 entries per endpoint or missing/invalid evidence stop rather than silently truncate. Some PR workflows only report results against a synthetic merge SHA; this version cannot attest those via the candidate head and will block. It does not download CI logs, retry failed remote CI, or fix merge conflicts automatically.

## 4. Merge only after review

Review the exact candidate and PR on GitHub, resolve comments and mark the draft ready there. Ensure repository branch protection is active and configured to enforce all required checks and approvals with no bypass. Once the report passes and GitHub confirms mergeability:

```powershell
polydev github merge owner/sample 7 --base main --sha <40-character-candidate-sha> --require-check test --require-check security --approve-merge --method squash
```

The merge command is deliberately separate and requires explicit human approval of the exact SHA. It refuses drafts, non-open PRs, forks, different bases, different head SHAs, non-PolyDev branches, missing/failed checks and non-clean mergeability. It rereads the PR immediately before sending GitHub's SHA-guarded merge request. GitHub is the authoritative final enforcement of approvals, trusted check sources and base updates; the local name-based CI gate cannot establish check-provider authenticity, branch-rule configuration, or atomic base-head consistency. Never use a bypass-enabled token. This is a user-operated merge gate, not cryptographic attestation that a PR was created by PolyDev; the branch pattern is a scope restriction, not provenance proof.

If GitHub does not confirm success, inspect the remote PR before retrying. A successful merge can trigger your existing CI/CD configuration; PolyDev does not itself deploy or roll back merged code. Revert merged changes through a reviewed PR. Resolve conflicts and remote CI failures manually for now, then re-review the new SHA; local automatic repair remains available within the bounded development workflow.

## Verification

New automated tests cover real local Git branches, commits and pushes to temporary bare repositories, mocked GitHub PR creation and merging, no-publish behavior, digest mismatch, clean-filter mutation, remote mismatch, dirty trees, stale PR heads, failed/pending/missing/duplicate checks, incomplete evidence, legacy statuses and draft/conflict gates. No live GitHub token, remote PR, Windows integration, production deployment, or live GQA instance was used. Existing GQA is unchanged.

GitHub REST reference: https://docs.github.com/en/rest/checks/runs , https://docs.github.com/en/rest/commits/statuses , https://docs.github.com/en/rest/pulls/pulls .

## v0.6 optional candidate source-review gate

See [Candidate QA](CANDIDATE_QA.md) for `github qa-review` and the optional `--gqa-project` plus `--gqa-review-id` flags on `github merge`. These supplement, not replace, CI and branch protection.
