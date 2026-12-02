# PolyDev v0.4 — Engineering team workflow

## Setup and usage

Install Python 3.11+, Git, and the appropriate language toolchains in a trusted local environment. Extract the package, create and activate a virtual environment, then run `python -m pip install -e ".[agent]"`. Set `OPENAI_API_KEY` and `OPENAI_MODEL` locally (do not commit credentials). The model must support Responses API function calling.

Preview routing without an API key:

```powershell
polydev team "Optimize login API and database queries" --path "apps/web/login.tsx"
```

On a trusted, clean Git worktree with `.polydev/` and build/cache outputs ignored:

```powershell
polydev develop "C:\path\to\project" "Fix the login API and add regression coverage" --team --check go-test --check go-vet --approve-writes --allow-exec --share-context --max-rounds 3 --max-steps 12
```

Choose checks matching the actual repo; Python example: `--check python-unittest`; TypeScript example: `--check typescript-check --check npm-test`. Named checks run from the repository root and may need existing dependencies. The tool does not automatically install them. Existing tests/config are frozen by the workflow; if the task requires changing them, use a separate reviewed change.

Add `--gqa-project <existing-project-uuid>` only if the GQA service is configured and running; see GQA_INTEGRATION.md. Its project must match the GitHub origin. GQA contributes historical results only. The local QA reviewer is a separate model conversation, not a substitute for new GQA execution.

Use `--review-model` to choose a model for the architect and reviewers instead of the developer model. It still uses the configured OpenAI client. Team mode is opt-in: omit `--team` for the original v0.3 single-review workflow.

## Workflow

1. Validate a clean Git repository and user permissions; record HEAD/index and visible file hashes, then run baseline checks.
2. Select initial specialist roles based on task words. The read-only architect inspects source and returns structured steps, risks and acceptance criteria; malformed or unread plans block implementation.
3. One implementation agent writes code inside the guarded workspace, using the architect's advice and selected roster. Existing protected files cannot be rewritten.
4. Expand the roster based on actual candidate paths, without dropping previously selected roles. If it exceeds `--max-specialists` (1–7, default 7), stop without skipping any selected role.
5. Run the fixed checks; failures trigger a bounded repair round, and infrastructure failures stop the run.
6. Obtain independent general review, then separate role-specific read-only reviews. Every required review must pass. Each reviewer must read all changed files, return valid structured JSON, and have no tool errors to pass.
7. Reject, repair and repeat within the configured round limit. Candidate changes during checks/reviews invalidate results. GQA warnings still require attention. No release is approved automatically.

| Role | Selection examples |
|---|---|
| Principal architect | Always in team mode, before development |
| Implementation engineer | Always; Go, TypeScript, Python and other languages |
| General independent reviewer | Always after local checks pass |
| Security | Auth, payments, session, secrets, authorization |
| Database | SQL, schema, migration, transactions |
| Backend | API, service, Go/Python and other server-language paths |
| Frontend | UI, components, HTML/CSS, JS/TS |
| Performance | Optimization, throughput, concurrency, caching |
| DevOps | Docker, CI, infrastructure, logging |
| Local principal QA | Always after general review passes |
| External GQA | Optional, repository-matched historical evidence |

Reports contain `team.selected` with role selection reasons, `team.architect`, each round's `specialist_reviews`, and `team_verdict` when the specialist phase completes. `candidate_verified` is a local workflow outcome, never a guarantee of correctness or release authorization. `review_required` and `blocked` return nonzero. Keep the JSON report private: it may contain project details and check output.

## Cost and limitations

Each selected role creates a separate model conversation with its own tool budget; reviews are sequential to make decisions and integrity checks auditable. Maximum roles, rounds and steps bound the number of model requests, not the dollar cost. In team mode with R rounds, S selected roles and T tool steps, a conservative upper bound is `(1 + R*(2+S))*(T+1)` requests, excluding separate GQA operations. Default 3/7/12 permits up to 364 model requests; typical runs may use far fewer. Reduce the step/round budget or use ordinary `develop` for small changes. A low specialist cap can cause a deliberate block. No token or dollar spending cap is implemented.

Routing is a deterministic heuristic, not comprehensive semantic analysis; unexpected risks can be missed, and additional reviewers may be needed. Specialists advise and review, rather than independently editing in parallel. Reviews share the selected model/provider by default, so their mistakes may correlate. The architect's plan is not mechanically proved. There is no fresh GQA candidate testing, model-provider integration certification, sandbox isolation, automatic GitHub merge or production deployment. Run only on code you trust and may share with your provider. Review results manually before releasing anything.
