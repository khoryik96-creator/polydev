# PolyDev v0.3 workflow guide

## Purpose

`develop` is a bounded, approval-gated local orchestration loop. It is designed
for trusted Git projects and does not run as an unattended production service.
Go, TypeScript and Python remain equal primary specialties.

1. Preflight: require a committed clean Git root, `.polydev/` ignored, explicit
   write/execution/model-sharing consent, and a fixed list of named checks.
2. Read optional historical GQA context; require the selected project URL to
   match the repository's GitHub origin. No GQA write or active execution.
3. Run the checks on the initial tree. Existing test failures are reported,
   while missing executables/timeouts block implementation.
4. Developer phase: bounded source inspection and file writes with local
   history. Existing files must be read before editing. Common tests and
   configuration are protected; new named regression test files may be added.
5. Run the same checks independently of the model. If any fail, supply the
   recorded failure evidence to the next repair round.
6. If checks pass, a separate model conversation with read-only tools must
   inspect every changed file and return a valid structured review. Changes
   requested or inconclusive results trigger a repair round. If there is no
   progress or the limit is reached, block. The reviewer may use the same
   model or a separately configured model ID; this is not human review.
7. Return the result, initial commit, visible changed paths, check evidence,
   review findings and (on local verification) a candidate content digest.

## Usage

```powershell
polydev develop "C:\repos\my-app" "Fix issue 123 without breaking existing behavior" --check go-test --check go-vet --approve-writes --allow-exec --share-context --max-rounds 3 --max-steps 12
```

Repeat `--check` to add up to eight distinct existing named commands. Set
`--review-model` to another available model if desired. Default 3 rounds,
maximum 5; each development/review phase allows 1–20 tool rounds (default 12).
Each live model request has a 90-second client timeout and no automatic API
retry. Check subprocesses have a 90-second timeout. These are not a global
wall-clock or token-cost cap; model provider billing still applies.

For optional GQA context, set local GQA environment credentials and add
`--gqa-project UUID`. Use an existing, least-privileged GQA account that can
read the selected project. GQA's historical results never certify current
source. A GQA outage or mismatch is reported as unavailable and prevents a
`candidate_verified` workflow verdict when GQA context was requested.

## Result semantics

- `candidate_verified` (exit 0): selected checks pass and separate review
  passes; optional historical GQA evidence has no blocking verdict. Still not
  release approved. It does not assert test completeness or correctness.
- `review_required` (exit 1): local evidence passes but requested historical
  GQA evidence is missing, unavailable, or needs attention.
- `blocked` (exit 1): unresolved checks, incomplete review, no changes,
  no progress, changed state, budget exhaustion or interrupted execution.
- Preflight errors return exit 2. No automatic Git commits/pushes/merges.

## Safety boundaries and recovery

Use a disposable branch/worktree with synthetic data and no credentials. The
check commands execute project-controlled code under your OS account, can
access files or the network, and can create side effects outside the tracked
candidate. They are not sandboxed; even environment filtering is best effort.
Do not run against production, untrusted repositories, or alongside other
editors/processes. `--share-context` permits transmitting source, project
notes and check logs to a model provider; these may contain sensitive data.
Model review is probabilistic. Protected filenames are heuristic, not a
security boundary; source can still change what tests do. Inspect all edits.

The snapshot covers Git-tracked and non-ignored untracked regular files;
ignored outputs are not attested. Symlinks and submodules are not supported.
Limits: 10,000 files and 256 MiB per snapshot, 128 KB per tool read/write.
Only simple root-level named checks are available; monorepos that require
custom working directories or setup are not yet fully supported.

Failures retain source edits for review. Use `git status`, `git diff`, and
`polydev history REPO`; `polydev rollback REPO --approve-rollback` restores
one eligible PolyDev edit after checking its content hash. Restore in reverse
order if necessary; no automatic destructive reset. Keep backups and use Git
for full recovery. Concurrent changes and external test side effects are not
recoverable by PolyDev. Do not put workflow JSON logs containing code or test
output into Git or shared locations. The workflow output itself is not a
persistent audit ledger, and no restart/resume is implemented yet.

## Verification

`python -m unittest discover -s tests -v` executes the suite. Workflow tests
use real local Git repositories and Python unittest processes, plus scripted
model responses and simulated GQA results. Live API and live GQA connectivity,
Windows portability, and actual Go/TypeScript project runs still require
integration verification. GQA active testing of candidate branches requires
additional GQA API and isolation work; do not bypass its existing protections.
