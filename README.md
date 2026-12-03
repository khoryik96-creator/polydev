# PolyDev v0.6 — Candidate-specific QA + regression evidence

PolyDev is a local, repository-aware developer agent, specializing equally in **Go, TypeScript, and Python**. It also covers JavaScript, HTML/CSS, SQL, Rust, Java, C#, C++, Kotlin, Swift, PHP and other languages as appropriate.

**New in v0.6:** Exact-commit GQA source-review gate for published PRs, changed-path coverage checks, optional SHA-bound merge gate, and local two-commit regression checks. Includes an opt-in GQA compatibility patch (not yet compiled or live-tested). See [candidate QA guide](docs/CANDIDATE_QA.md).

**New in v0.5:** Optional `polydev github develop`, `github status` and `github merge` provide approval-gated feature branch creation, verified candidate publishing, draft PRs, exact-SHA CI monitoring and explicit merge. See the [GitHub delivery guide](docs/GITHUB.md). The ordinary `develop` command remains local-only.

**New in v0.4:** Opt-in `develop --team` adds a read-only architect, deterministic specialist routing, separate role-specific code reviews, and unanimous review gates. `polydev team` previews routing offline. See [team guide](docs/TEAM.md).

**New in v0.3:** `develop` runs a baseline, performs approval-gated model-assisted changes, reruns fixed checks, obtains a separate read-only model review, and repairs failures within a finite round budget. GQA can contribute project-matched historical QA context, but cannot attest the unpushed candidate. See [workflow guide](docs/WORKFLOW.md).

**New in v0.2:** Connects to the existing [GQA](https://github.com/khoryik96-creator/GQA) QA command center through its loopback-only API, evaluates existing QA evidence, adds user-controlled project notes, local write backups and explicit rollback, plus a combined local-check/QA verification command.

This is a **working local prototype**, not a production-ready autonomous team. It does **not** embed/fork GQA, modify the GQA database, turn GQA into a privileged code runner, or guarantee full application QA coverage.

## Architecture

```text
                         PolyDev CLI + development agent
                          (Go / TypeScript / Python)
                           /         |            \
              Local repository   Local history     GQA adapter
              (read/edit/test)   & notes           (loopback API)
                                                       |
                                                GQA Go API :8080
                                                       |
                                          Auth/RBAC, reviews, QA history
                                                       |
                                         GQA's existing QA workers and DB
```

GQA remains an **independent local service**. The integration invokes its documented HTTP endpoints. There is no Git branch merge between two unrelated codebases, no copying its Postgres state, and no change to its Docker configuration.

## Install on Windows PowerShell

Requires Python 3.11+; Git is recommended. Download/extract this package.

```powershell
cd "C:\path\to\PolyDev_v0.6"
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[agent]"

# These two commands are fully offline and do not need an OpenAI API key:
polydev scan "C:\path\to\your-repository"
polydev memory add "C:\path\to\your-repository" "Use typed API contracts and add regression tests"
```

## Find symbols and imports locally

`polydev index` lists named definitions and static imports with repository-relative paths and line ranges. Python works with the base install. Install the optional parsers for Go (`.go`) and TypeScript (`.ts` and `.tsx`), alongside the agent extra if you use it.

```powershell
python -m pip install -e ".[index]"
polydev index "C:\path\to\your-repository" --query Server --limit 20
```

Search matches names and paths case-insensitively, with exact symbol names first. The JSON output reports unavailable parsers, skipped files, and scan or result limits. Each scan examines up to 2,000 files within a 16 MB source read budget and a 128 KB per-file limit.

```powershell
polydev index . --dependencies --impact src/service.py --cache
```

`--dependencies` maps static imports to local source candidates in ordinary Python package and `src` layouts, Go modules with local `go.mod` files, and relative TypeScript imports. Python from-imports can add an edge to a same-named submodule. Go resolution uses discovered module paths. Build tags, `go.work`, `replace` directives, and custom TypeScript aliases are outside the graph's coverage. External, ambiguous, and dynamic imports can remain unresolved.

Repeat `--impact PATH` for multiple changed files. The report lists known transitive dependents and their shortest distance from a changed file. It flags unindexed inputs and scan limits. Treat the result as a guide for choosing tests. Runtime calls, configuration changes, and dependencies outside the indexed graph can affect additional files.

Indexing is read-only by default. `--cache` writes parsed metadata to `.polydev/index.json` for a trusted workspace. Each run still reads source to verify its content hash, then skips parsing unchanged files. Dependency resolution uses the current file list and Go manifests. Ignore `.polydev/` in Git to keep the cache local.

## Use development agent (OpenAI API key required)

Your ChatGPT subscription is separate from OpenAI API billing. Configure the API key securely in your local environment (never in Git).

```powershell
$env:OPENAI_API_KEY = "your-api-key"
$env:OPENAI_MODEL = "your-available-model-id"

polydev plan "C:\path\to\your-repository" "Propose a safe refactor and tests"
polydev run "C:\path\to\your-repository" "Implement an API validation fix and add tests"
polydev run "C:\path\to\your-repository" "Fix issue and verify" --allow-exec
```

Default write mode prompts for each file diff. Opt in to `--approve-writes` only for trusted disposable branches. Test execution requires `--allow-exec` because repository scripts can execute arbitrary commands or access the network. The agent has no arbitrary-shell, Git push, merge, or deployment tool.

### Bounded autonomous development (new)

Use a clean, disposable Git branch or worktree. Ignore `.polydev/` and generated build/test output. Configure `OPENAI_MODEL` and your API key as above. Explicitly allow file changes, local code execution and model context sharing:

```powershell
polydev develop "C:\path\to\your-repository" "Fix the API validation bug and add regression tests" --check python-unittest --approve-writes --allow-exec --share-context --max-rounds 3
```

Replace the named check with your actual project checks (`go-test`, `go-vet`, `typescript-check`, `npm-test`, etc.; repeat `--check`). Add `--gqa-project YOUR-UUID` to read existing QA evidence from a matching GQA project. Optionally specify `--review-model MODEL-ID` to use a different model for the independent review. Both model stages use the configured OpenAI provider.

`candidate_verified` means the selected local checks passed and the model reviewer inspected every changed file and returned a pass. It is **not** release approval or comprehensive coverage. `review_required` and `blocked` return nonzero. Edits remain local and are retained even if interrupted; inspect `git diff` and `git status` before deciding what to commit. Existing test/config edits are deliberately restricted. The ordinary `develop` command performs no commits, pushes, PRs, deployments, or fresh GQA tests. The separate v0.5 `github` commands provide explicitly authorized delivery. The [workflow guide](docs/WORKFLOW.md) explains limitations and recovery.

### Use existing GQA

Start GQA separately from its GitHub repository. Follow its own README and keep it bound to localhost; do not expose the experimental Docker broker. If GQA was installed before, preserve your original `.env` and database volume. PolyDev never starts or rebuilds GQA automatically.

```powershell
# Configure client access only in the current PowerShell session.
$env:GQA_URL = "http://127.0.0.1:8080"
$env:GQA_ALLOWED_ORIGIN = "http://localhost:3000"
$env:GQA_EMAIL = "admin@gqa.local"
$env:GQA_PASSWORD = "your-existing-GQA-account-password"

polydev qa health
polydev qa projects
# Replace with the UUID of a project returned by the previous command:
polydev qa quality "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
polydev qa plans "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
polydev qa reviews "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
```

**No credential is saved in PolyDev settings.** Environment variables are read locally by the GQA adapter and are not forwarded to the development model in tool output. Prefer an OS-managed secret store over typing credentials directly into shared terminals. Clear environment variables after use.

To explicitly initiate an **AI code review of the project's public GitHub repository**, with potential API-provider costs:

```powershell
polydev qa start-review "YOUR-GQA-PROJECT-UUID" --focus "security and concurrency" --approve
```

To request a **QA plan without running tests**, use:

```powershell
polydev qa start-plan "YOUR-GQA-PROJECT-UUID" "Test the login flow, API errors and role restrictions" --environment local --approve
```

These two commands (`start-plan` and `start-review`) are the only GQA operations in PolyDev that change server state. It is intentionally **not** exposed as an autonomous model tool. Reviews run asynchronously in GQA; inspect results with `polydev qa reviews` or `polydev qa review PROJECT_UUID REVIEW_UUID`. GQA's own role checks still apply. A review with no findings does not prove the code is correct.

### Combined checks and GQA quality assessment

```powershell
# Local tests, with explicit execution permission:
polydev verify "C:\path\to\your-repository" --check python-unittest --allow-exec

# Existing GQA regression history only; does not run any tests:
polydev verify "C:\path\to\your-repository" --gqa-project "YOUR-GQA-PROJECT-UUID"

# Combined view (manual test execution plus historical GQA):
polydev verify "C:\path\to\your-repository" --check python-unittest --allow-exec --gqa-project "YOUR-GQA-PROJECT-UUID"

# GQA context can also be read by the model in a development session:
polydev run "C:\path\to\your-repository" "Review and fix failing code" --gqa-project "YOUR-GQA-PROJECT-UUID"
```

`verify` returns a machine-readable JSON report and exits nonzero for blocked/inconclusive evidence. Output verdicts include `blocked`, `review_required`, `insufficient_evidence`, `historical_evidence_only`, and `checks_passed_not_release_approved`. All reports explicitly say `release_approved: false`. **GQA records may be about its demo fixture or a different commit**, so they cannot certify your current working tree or an actual production application.

### Project memory, backups and rollback

```powershell
polydev memory add "C:\path\to\your-repository" "Architecture decision: use Postgres transactions"
polydev memory list "C:\path\to\your-repository"
polydev memory remove "C:\path\to\your-repository" 1
polydev history "C:\path\to\your-repository"
polydev rollback "C:\path\to\your-repository" --approve-rollback
```

Notes and backup files live under `REPO/.polydev/` (gitignored by the included `.gitignore`; make sure the target repository also ignores `.polydev/`). **Backups contain previous source code** and must be protected like the rest of your repository. Rollback refuses to overwrite files that have changed since PolyDev last wrote them. It is not a Git replacement and is intended for local changes only. Never put credentials or customer records into memory notes.

## Verification and limitations

- Unit tests: `python -m unittest discover -s tests -v`
- Bytecode check: `python -m compileall -q polydev`
- Integration test exercises a **fake local GQA HTTP service** for login, project and QA endpoints. Live GQA Docker/API interoperability has **not** been verified on your machine.
- OpenAI model calls use the existing Responses API wrapper. Mocked calls were tested; no separately billed live model execution has been verified.
- No real GQA test plans, Docker worker executions, Git merges, branch pushes, PRs, or deployments were performed.
- Future phases: guarded branch/PR management, automatic repair iterations with provenance, container/VM isolation, richer semantic code search, specialized reviewers, and stronger release gates.

See `docs/ARCHITECTURE.md`, `docs/GQA_INTEGRATION.md`, and `docs/SECURITY.md` for the trust boundaries.
