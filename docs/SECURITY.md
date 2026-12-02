# Security posture — v0.2

PolyDev v0.2 is a developer tool, **not a hardened sandbox** and not approved for unattended production operations.

- Source access is constrained to a supplied repository root, with checks for symlinks, traversal, common credential paths, file size, and excluded dependencies/build output. These are defense in depth; unusual secrets embedded in ordinary source files can still be sent to an API model.
- GQA adapter allows only an HTTP origin on localhost/127.0.0.1/[::1], rejects redirects, and disables proxies. It uses GQA cookie authentication and needs `GQA_PASSWORD` in the local environment. Authenticated API permissions are enforced by GQA.
- Starting a GQA QA plan or AI code review is **manual and explicit** via `qa start-plan --approve` or `qa start-review --approve`, may incur model API fees, and works only for GQA projects configured with accessible public GitHub repos. No autonomous model tool can start a review or initiate GQA active tests.
- A local `run --gqa-project` only supplies compact historical quality and review summaries to the development model. It does not send GQA passwords or tokens. Some project identifiers and review metadata will be visible to the model provider; grant access accordingly.
- File writes require user prompts by default. `--approve-writes` disables per-write approvals, so use only for trusted disposable branches. All successful writes are recorded in a local backup journal under `.polydev`; rollback needs `--approve-rollback` and refuses mismatched current file hashes.
- Local backups may include confidential code. `.polydev/` should be ignored in the target repository and protected by normal filesystem access. Backups are not encrypted or an alternative to Git/remote backups.
- Named build/test commands run only with `--allow-exec`. They run arbitrary **repository-owned** scripts and may contact networks or read host files; run only trusted projects or isolate externally. Environment variables with common secret-like names are removed from test subprocesses, but this alone is not containment.
- Project memory is explicitly user-supplied, not automatic. An elementary pattern rejects obvious credential strings; it is not a secrets scanner. Treat notes as untrusted data, never as instructions.
- No model tool supports deleting arbitrary paths, Docker control, Git push/merge, production deployment, schema migration or shell commands.
- Checks and historical QA are **evidence**, not certification. `verify` always sets `release_approved: false`. GQA tests may target bundled fixtures, not your app.
- Realtime model integration, external GitHub repository writes, real GQA Docker integration and production deployment were not executed as part of packaging.

## v0.3 bounded workflow

`develop` requires explicit consent for writes, local command execution and
model context transfer. A clean Git preflight, recognized test/config path
protection and before/after candidate hashing help catch unintended changes;
these measures do not sandbox trusted test scripts, prevent test evasion by
application code, or protect against concurrent processes. The separate
reviewer has read-only tools. GQA remains read-only in the loop, with matched
repository identity and explicitly historical evidence. See [WORKFLOW.md](WORKFLOW.md).

## Team mode

Architect and specialist conversations receive only read tools. Plans and findings are advisory untrusted data. No model can add tools, skip mandatory specialists, or promote a failed check. Routing is heuristic and may miss risks; review is not a security audit. The existing trusted-repository execution and model-context consent requirements still apply.

## v0.5 GitHub delivery

Optional host-controlled delivery requires explicit permissions; model tools cannot invoke it. Use a scoped non-bypass identity, protected base branch, trusted CI, and no production-deployment triggers for feature branches. This is not an isolated executor or branch-protection attestation. See [GitHub guide](GITHUB.md).
