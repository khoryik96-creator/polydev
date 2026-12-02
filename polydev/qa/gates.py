"""Conservative assessment of QA evidence; does not execute tests."""
from __future__ import annotations

import re
from typing import Any


def local_check_issue(name: str, result: dict) -> str | None:
    """Return why a check result cannot be used as test evidence."""
    if result.get("error"):
        return result["error"]
    code = result.get("exit_code")
    if result.get("executed") is not True or type(code) is not int:
        return "Check did not produce an exit code"
    if name == "python-unittest" and code in (0, 5) and re.search(r"\bRan 0 tests?\b", result.get("stderr", "")):
        return "No unittest tests ran"
    if name == "python-test" and code == 5:
        return "No pytest tests ran"
    return None


def assess_quality(quality: dict[str, Any], reviews: list[dict] | None = None) -> dict:
    """Summarize historical GQA evidence without claiming a release is safe.

    Fail closed on malformed or insufficient data. GQA might have tested a
    bundled fixture rather than the current project commit; this evaluator
    never claims that a real deployment is verified.
    """
    reasons: list[str] = []
    fields = ("sample_runs", "scenarios", "failing", "regressions", "infrastructure_failures")
    if not isinstance(quality, dict) or any(
        not isinstance(quality.get(key), int) or isinstance(quality.get(key), bool)
        or quality[key] < 0 for key in fields
    ):
        return {"verdict": "insufficient_evidence", "reasons": ["Malformed or missing GQA quality fields"],
                "release_approved": False}

    if quality["failing"] or quality["regressions"] or quality["infrastructure_failures"]:
        reasons.append("GQA recorded failures, regressions, or infrastructure interruptions")
        verdict = "blocked"
    elif quality["sample_runs"] == 0 or quality["scenarios"] == 0:
        reasons.append("No completed comparable QA scenario evidence")
        verdict = "insufficient_evidence"
    elif quality.get("truncated"):
        reasons.append("Historical QA window was truncated")
        verdict = "review_required"
    else:
        verdict = "historical_checks_passed"
        reasons.append("Recorded scenarios have no currently reported failures; this is not a new test run")

    if reviews is not None:
        if not isinstance(reviews, list):
            return {"verdict": "insufficient_evidence", "reasons": ["Malformed GQA review history"],
                    "release_approved": False}
        if not reviews:
            reasons.append("No completed model-assisted code reviews found")
            if verdict == "historical_checks_passed":
                verdict = "review_required"
        else:
            latest = reviews[0]
            if not isinstance(latest, dict) or latest.get("status") != "completed":
                reasons.append("Latest GQA code review is not completed")
                if verdict == "historical_checks_passed":
                    verdict = "review_required"
            else:
                counts = latest.get("severity_counts")
                if not isinstance(counts, dict):
                    reasons.append("Code review severity evidence is missing")
                    if verdict == "historical_checks_passed":
                        verdict = "review_required"
                elif any(isinstance(counts.get(k, 0), bool) or not isinstance(counts.get(k, 0), int)
                         or counts.get(k, 0) < 0 for k in ("critical", "high")):
                    reasons.append("Code review severity counts are invalid")
                    if verdict == "historical_checks_passed":
                        verdict = "review_required"
                elif counts.get("critical", 0) or counts.get("high", 0):
                    reasons.append("GQA reported suspected high/critical findings; investigate and reproduce")
                    if verdict == "historical_checks_passed":
                        verdict = "review_required"
                if latest.get("files_skipped", 0):
                    reasons.append("GQA did not review all eligible source files")
    return {"verdict": verdict, "reasons": reasons, "release_approved": False,
            "source": "historical_GQA_evidence", "sample_runs": quality["sample_runs"],
            "scenarios": quality["scenarios"]}
