"""CLI for PolyDev v0.5: repository work plus optional GQA service adapter."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .scanner import inspect


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="polydev", description="PolyDev — polyglot engineering orchestrator (Go / TypeScript / Python)")
    subs = parser.add_subparsers(dest="command", required=True)
    scanner = subs.add_parser("scan", help="Local read-only repository inventory")
    scanner.add_argument("repo", type=Path)
    index = subs.add_parser("index", help="Find symbols and imports in local Python, Go, and TypeScript files")
    index.add_argument("repo", type=Path)
    index.add_argument("--query", help="Find entries by name or path")
    index.add_argument("--limit", type=int, default=100, help="Maximum rows per results list (1..500)")
    index.add_argument("--dependencies", action="store_true", help="Resolve static imports to indexed local files")
    index.add_argument("--impact", action="append", metavar="PATH", help="Find dependents of a changed repository-relative file (repeatable)")
    index.add_argument("--cache", action="store_true", help="Reuse and update the local .polydev/index.json cache")
    for name in ("plan", "run"):
        sub = subs.add_parser(name, help="Model-assisted planning" if name == "plan" else "Approval-gated development")
        sub.add_argument("repo", type=Path)
        sub.add_argument("task", help="Task to plan or implement")
        sub.add_argument("--model", default=os.getenv("OPENAI_MODEL", ""))
        if name == "run":
            sub.add_argument("--approve-writes", action="store_true", help="Preapprove all source writes (trusted projects only)")
            sub.add_argument("--allow-exec", action="store_true", help="Permit named tests/builds on trusted code")
            sub.add_argument("--max-steps", type=int, default=12)
            sub.add_argument("--gqa-project", help="Existing GQA project UUID; read-only QA context")

    dev = subs.add_parser("develop", help="Bounded implement/check/review/repair workflow for trusted Git projects")
    dev.add_argument("repo", type=Path)
    dev.add_argument("task")
    dev.add_argument("--model", default=os.getenv("OPENAI_MODEL", ""))
    dev.add_argument("--review-model", help="Optional separate review model")
    dev.add_argument("--check", action="append", required=True, help="Fixed named check; repeatable")
    dev.add_argument("--approve-writes", action="store_true")
    dev.add_argument("--allow-exec", action="store_true")
    dev.add_argument("--share-context", action="store_true", help="Authorize sending source, notes and check output to the model provider")
    dev.add_argument("--max-rounds", type=int, default=3)
    dev.add_argument("--max-steps", type=int, default=12)
    dev.add_argument("--gqa-project", help="Optional existing GQA project UUID for historical QA context")

    dev.add_argument("--team", action="store_true", help="Enable architect and task-routed specialist reviews (extra model calls)")
    dev.add_argument("--max-specialists", type=int, default=7, help="Maximum required specialist roles (1..7); insufficient cap blocks workflow")
    roster = subs.add_parser("team", help="Preview specialist routing offline; no model calls")
    roster.add_argument("task")
    roster.add_argument("--path", action="append", default=[], help="Candidate path for routing; repeatable")

    gh = subs.add_parser("github", help="Explicitly gated GitHub delivery and CI checks")
    ghsub = gh.add_subparsers(dest="gh_command", required=True)
    delivery = ghsub.add_parser("develop", help="Develop on a fresh branch; optionally publish draft PR")
    delivery.add_argument("repo", type=Path)
    delivery.add_argument("task")
    delivery.add_argument("--repository", required=True, help="Explicit owner/repository")
    delivery.add_argument("--base", required=True)
    delivery.add_argument("--title", required=True)
    delivery.add_argument("--model", default=os.getenv("OPENAI_MODEL", ""))
    delivery.add_argument("--review-model")
    delivery.add_argument("--check", action="append", required=True)
    for permission in ("approve-branch", "approve-publish", "approve-writes", "allow-exec", "share-context", "team"):
        delivery.add_argument("--"+permission, action="store_true")
    delivery.add_argument("--max-rounds", type=int, default=3)
    delivery.add_argument("--max-steps", type=int, default=12)
    delivery.add_argument("--max-specialists", type=int, default=7)
    delivery.add_argument("--gqa-project")
    for action in ("status", "merge"):
        sub = ghsub.add_parser(action, help="Check exact PR SHA" if action=="status" else "Merge explicitly approved exact PR SHA")
        sub.add_argument("repository")
        sub.add_argument("number", type=int)
        sub.add_argument("--base", required=True)
        sub.add_argument("--sha", required=True)
        sub.add_argument("--require-check", action="append", required=True)
        if action=="status":
            sub.add_argument("--wait-seconds", type=int, default=0)
        else:
            sub.add_argument("--approve-merge", action="store_true")
            sub.add_argument("--method", choices=["merge","squash","rebase"], default="squash")
            sub.add_argument("--gqa-project")
            sub.add_argument("--gqa-review-id")
    candidate = ghsub.add_parser("qa-review", help="Start or assess an exact-commit GQA candidate review")
    candidate.add_argument("repository")
    candidate.add_argument("number", type=int)
    candidate.add_argument("--base", required=True)
    candidate.add_argument("--sha", required=True)
    candidate.add_argument("--gqa-project", required=True)
    candidate.add_argument("--review-id")
    candidate.add_argument("--approve", action="store_true")
    candidate.add_argument("--wait-seconds", type=int, default=0)
    candidate.add_argument("--focus", default="")

    qa = subs.add_parser("qa", help="Query the separately running local GQA service")
    qa_sub = qa.add_subparsers(dest="qa_command", required=True)
    qa_sub.add_parser("health", help="Unprotected health endpoint; GQA login not needed")
    qa_sub.add_parser("projects", help="List available GQA projects (GQA_PASSWORD required)")
    for name in ("quality", "plans", "reviews"):
        x = qa_sub.add_parser(name)
        x.add_argument("project_id")
    x = qa_sub.add_parser("start-plan", help="EXPLICITLY create a QA plan without executing it")
    x.add_argument("project_id")
    x.add_argument("prompt")
    x.add_argument("--environment", default="local", choices=["local", "staging"])
    x.add_argument("--approve", action="store_true", help="Authorize generating and storing this QA plan")
    x = qa_sub.add_parser("review", help="Read an existing GQA review")
    x.add_argument("project_id")
    x.add_argument("review_id")
    x = qa_sub.add_parser("start-review", help="EXPLICITLY start a code review of the project's public GitHub repo")
    x.add_argument("project_id")
    x.add_argument("--focus", default="")
    x.add_argument("--approve", action="store_true", help="Authorize this server-side model review and possible provider costs")

    compare = qa_sub.add_parser("compare-checks", help="Compare fixed checks on two exact trusted Git commits")
    compare.add_argument("repo", type=Path)
    compare.add_argument("--base-sha", required=True)
    compare.add_argument("--sha", required=True)
    compare.add_argument("--check", action="append", required=True)
    compare.add_argument("--regression-test", help="Optional identical new Python unittest file")
    compare.add_argument("--allow-exec", action="store_true")

    v = subs.add_parser("verify", help="Run approved local checks and/or evaluate historical GQA results")
    v.add_argument("repo", type=Path)
    v.add_argument("--check", action="append", default=[], help="Named check; repeatable (e.g. python-unittest)")
    v.add_argument("--allow-exec", action="store_true", help="Authorize local test/build execution")
    v.add_argument("--gqa-project", help="GQA project UUID for historical QA review")

    mem = subs.add_parser("memory", help="Manage opt-in local project notes; never store credentials")
    memsub = mem.add_subparsers(dest="mem_command", required=True)
    for name in ("list", "add", "remove"):
        x = memsub.add_parser(name)
        x.add_argument("repo", type=Path)
        if name == "add":
            x.add_argument("note")
        if name == "remove":
            x.add_argument("entry_id", type=int)

    hist = subs.add_parser("history", help="Inspect PolyDev local write history")
    hist.add_argument("repo", type=Path)
    rollback = subs.add_parser("rollback", help="Restore the last PolyDev edit if file unchanged")
    rollback.add_argument("repo", type=Path)
    rollback.add_argument("--approve-rollback", action="store_true", help="Explicitly approve restore/removal of the last modified file")
    return parser


def _json(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "scan":
            _json(inspect(args.repo))
        elif args.command == "index":
            from .index import build_index
            _json(build_index(args.repo, query=args.query, limit=args.limit,
                              dependencies=args.dependencies, impact_paths=args.impact, use_cache=args.cache))
        elif args.command in ("plan", "run"):
            from .agent import run_agent
            print(run_agent(args.repo, args.task, args.model, mode=args.command,
                            approve_writes=getattr(args, "approve_writes", False),
                            allow_exec=getattr(args, "allow_exec", False),
                            max_steps=getattr(args, "max_steps", 12),
                            gqa_project=getattr(args, "gqa_project", None)))
        elif args.command == "develop":
            from .workflow import develop
            report = develop(args.repo, args.task, args.model, checks=args.check,
                             approve_writes=args.approve_writes, allow_exec=args.allow_exec,
                             share_context=args.share_context, max_rounds=args.max_rounds,
                             max_steps=args.max_steps, reviewer_model=args.review_model,
                             gqa_project=args.gqa_project, team=args.team, max_specialists=args.max_specialists)
            _json(report)
            return 0 if report["verdict"] == "candidate_verified" else 1
        elif args.command == "team":
            from .team import route
            _json({"architect":"principal architect", "specialists":route(args.task,args.path), "gqa":"optional historical evidence only"})
        elif args.command == "github":
            from .github import GitHub, deliver, ci_status, merge_pr
            if args.gh_command == "develop":
                report = deliver(args.repo,args.task,args.model,repo=args.repository,base=args.base,title=args.title,
                    approve_branch=args.approve_branch,approve_publish=args.approve_publish,
                    checks=args.check,approve_writes=args.approve_writes,allow_exec=args.allow_exec,
                    share_context=args.share_context,max_rounds=args.max_rounds,max_steps=args.max_steps,
                    reviewer_model=args.review_model,gqa_project=args.gqa_project,team=args.team,max_specialists=args.max_specialists)
                _json(report)
                return 0 if report["status"] in ("verified_local_only","draft_pr_created") else 1
            api=GitHub(args.repository)
            if args.gh_command == "qa-review":
                from .qa.candidate import candidate_review
                report=candidate_review(api,args.number,args.base,args.sha,args.gqa_project,review_id=args.review_id,approve=args.approve,wait_seconds=args.wait_seconds,focus=args.focus)
                _json(report)
                return 0 if report["verdict"] == "candidate_review_passed" else 1
            if args.gh_command == "status":
                report=ci_status(api,args.number,args.base,args.sha,args.require_check,wait_seconds=args.wait_seconds)
                _json(report)
                return 0 if report["ci"]["passed"] else 1
            report=merge_pr(api,args.number,args.base,args.sha,args.require_check,approve_merge=args.approve_merge,method=args.method,gqa_project=args.gqa_project,gqa_review_id=args.gqa_review_id)
            _json(report)
            return 0 if report["merged"] else 1
        elif args.command == "qa":
            from .qa.gqa import GQAClient
            if args.qa_command == "compare-checks":
                from .qa.regression import compare_checks
                report=compare_checks(args.repo,args.base_sha,args.sha,args.check,allow_exec=args.allow_exec,regression_test=args.regression_test)
                _json(report)
                return 0 if report["verdict"] in {"base_failed_candidate_passed","both_passed"} else 1
            client = GQAClient()
            if args.qa_command == "health":
                _json(client.health())
            elif args.qa_command == "projects":
                _json(client.projects())
            elif args.qa_command == "quality":
                _json(client.quality(args.project_id))
            elif args.qa_command == "plans":
                _json(client.plans(args.project_id))
            elif args.qa_command == "start-plan":
                _json(client.start_plan(args.project_id, prompt=args.prompt,
                                        environment=args.environment, approve=args.approve))
            elif args.qa_command == "reviews":
                _json(client.reviews(args.project_id))
            elif args.qa_command == "review":
                _json(client.review(args.project_id, args.review_id))
            elif args.qa_command == "start-review":
                _json(client.start_code_review(args.project_id, focus=args.focus, approve=args.approve))
        elif args.command == "verify":
            from .verify import verify
            report = verify(args.repo, checks=args.check, allow_exec=args.allow_exec,
                            gqa_project=args.gqa_project)
            _json(report)
            return 0 if report["verdict"] == "checks_passed_not_release_approved" else 1
        elif args.command == "memory":
            from .memory import ProjectMemory
            memory = ProjectMemory(args.repo)
            if args.mem_command == "list":
                _json(memory.list())
            elif args.mem_command == "add":
                _json(memory.add(args.note))
            else:
                _json({"removed": memory.remove(args.entry_id)})
        elif args.command == "history":
            from .workspace import Workspace
            _json(Workspace(args.repo).write_history())
        elif args.command == "rollback":
            from .workspace import Workspace
            _json(Workspace(args.repo).rollback_last(approve=args.approve_rollback))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"polydev: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
