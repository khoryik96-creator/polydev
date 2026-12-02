# PolyDev v0.2 — Architecture and rollout

```
Developer prompt
      |
  PolyDev CLI -> stack scanner -> optional notes (.polydev/memory.json)
      |
  OpenAI Responses API (optional; separate billing)
      |
  Bounded tool loop
   |        |          |
 local read  write tool  named tests   GQA read-only adapter
   |        |          |                    |
   |   approval gate    |                  local GQA Go API
   |        |         --allow-exec           | 
   |   backup journal                      Auth/RBAC/DB/QA runners
   |   manual rollback                     (owned and operated by GQA)
   v        v          v                    v
       Evidence-based result + manual review
```

- Go / TypeScript / Python are co-equal specialties in `AGENTS.md`, `profiles/languages.json`, and `polydev/agent_instructions.md`.
- There is **one orchestrator** with logical engineering roles, not a distributed multi-agent implementation.
- The model may iterate file edits and named checks for a configurable number of tool rounds; there is no automatic guarantee of completion, tests, or quality.
- A `GQAClient` is opt-in and loopback-only. It can check health, authenticate, list projects, read historical quality/reviews/plans, and allow human-triggered QA planning or code review (never active test execution).
- `verify` combines evidence from approved named local checks and historical GQA reports, but deliberately does not approve a release.
- `ProjectMemory` stores manually supplied bounded context in local files, never automatic conversation history. `LocalHistory` keeps guarded source snapshots for explicit rollback.
- No GitHub write integration, remote repo agent execution, Docker control, deployments or privileged commands are exposed.

## Current limitations and priority order

1. **P0:** Verify local workflows on the target Windows machine and real GQA instance; add repo-compatible test selection and failure triage.
2. **P0:** Execute checks in an isolated environment with filesystem/network restrictions (the current allowlisted commands still execute full repository code).
3. **P1:** Introduce structured patch-based edits, bounded code-index retrieval, small targeted fixes, and reliable incremental test loops.
4. **P1:** Add human-approval-gated GitHub branches, PRs, CI checks and merge workflow; keep production deployment separately gated.
5. **P1:** Build a robust GQA test-run attestation keyed by commit SHA, approved environment, test digest, and source snapshot.
6. **P2:** Add independent specialist agents and multiple provider adapters with clear cost/permission isolation.

These are roadmap items, not shipped claims.

## v0.3 orchestration

`polydev.workflow.develop` controls a bounded baseline → development → fixed
checks → read-only review → repair loop. The developer and reviewer start
separate model conversations. The controller, not a model, decides verdicts
from recorded check exit codes, candidate state and review schema. GQA's
optional historical evidence is repository-matched but is not candidate
attestation. See [WORKFLOW.md](WORKFLOW.md).

## v0.4 specialist orchestration

The optional team layer deterministically routes from task keywords and actual changed paths. The architect reads before implementation; separate read-only specialist conversations review a candidate after the fixed checks and principal review. Every selected role is required, selections are monotonic within the run, and a cap violation blocks the candidate. GQA remains a distinct historical evidence source. All writes remain centralized in the candidate workspace.

## v0.5 delivery boundary

`polydev.github` wraps `develop` only with explicit approvals, verifies the local candidate and committed tree, and invokes Git and the fixed GitHub REST API. `github status` and `github merge` are separate exact-SHA operations. Model tool access has not changed. See [GitHub guide](GITHUB.md) for the security boundary and limitations.
