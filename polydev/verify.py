"""Evidence-aware local checks plus existing GQA history; no automatic releases."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .qa.gates import assess_quality, local_check_issue
from .qa.gqa import GQAClient
from .workspace import Workspace, CHECKS


def verify(root: Path, *, checks: list[str] | None = None, allow_exec: bool = False,
           gqa_project: str | None = None, client: GQAClient | None = None) -> dict[str, Any]:
    checks = checks or []
    if not checks and not gqa_project:
        raise ValueError("Choose at least one local --check or --gqa-project")
    if checks and not allow_exec:
        raise ValueError("Local checks execute repository code: pass --allow-exec for trusted repos")
    for name in checks:
        if name not in CHECKS:
            raise ValueError(f"Unknown check: {name}")
    ws = Workspace(root, allow_exec=allow_exec)
    local_results: list[dict] = []
    for name in checks:
        result = ws.run_check(name)
        issue = local_check_issue(name, result)
        local_results.append({"name": name, "passed": issue is None and result.get("exit_code") == 0,
                              "exit_code": result.get("exit_code"),
                              "error": issue,
                              "stdout_tail": result.get("stdout", "")[-3000:],
                              "stderr_tail": result.get("stderr", "")[-3000:]})
    qa_result = None
    if gqa_project:
        gqa = client or GQAClient()
        qa_result = assess_quality(gqa.quality(gqa_project), gqa.reviews(gqa_project))

    local_passed = bool(local_results) and all(x["passed"] for x in local_results)
    # A historical QA result cannot certify current source, nor can a local
    # unit-test pass validate the whole deployed system.
    if any(not x["passed"] for x in local_results) or (
        qa_result and qa_result["verdict"] == "blocked"
    ):
        verdict = "blocked"
    elif qa_result and qa_result["verdict"] in {"insufficient_evidence", "review_required"}:
        verdict = qa_result["verdict"]
    elif local_passed:
        verdict = "checks_passed_not_release_approved"
    elif qa_result:
        verdict = "historical_evidence_only"
    else:
        verdict = "insufficient_evidence"
    return {"verdict": verdict, "release_approved": False,
            "local_checks": local_results, "gqa": qa_result,
            "caveat": "GQA data describes recorded historical runs, not a new test of the current working tree; no deployment was performed."}
