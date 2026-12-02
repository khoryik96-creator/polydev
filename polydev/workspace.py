"""Workspace-bound operations. Not a hardened sandbox or secret-detection system."""
from __future__ import annotations

import difflib
import os
import subprocess
import stat
import tempfile
from pathlib import Path

from .scanner import IGNORED_DIRS, safe_walk
from .history import LocalHistory, HistoryError

MAX_READ = 128_000
MAX_WRITE = 128_000
MAX_RESULT = 12_000
BLOCKED_PARTS = IGNORED_DIRS | {".ssh", ".aws", ".gnupg", ".git"}
BLOCKED_FILES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", "credentials", "credentials.json"}
BLOCKED_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore"}
CHECKS = {
    "go-test": ["go", "test", "-count=1", "./..."],
    "go-vet": ["go", "vet", "./..."],
    "go-build": ["go", "build", "./..."],
    "python-test": ["python", "-m", "pytest", "-q"],
    "python-unittest": ["python", "-m", "unittest", "discover", "-s", "tests"],
    "python-compile": ["python", "-m", "compileall", "-q", "."],
    "typescript-check": ["npx", "--no-install", "tsc", "--noEmit"],
    "npm-test": ["npm", "test"],
    "npm-build": ["npm", "run", "build"],
    "cargo-test": ["cargo", "test"],
}


class WorkspaceError(ValueError):
    pass


class Workspace:
    def __init__(self, root: Path, approve_writes: bool = False, allow_exec: bool = False):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise WorkspaceError("Repository root is not a directory")
        self.approve_writes = approve_writes
        self.allow_exec = allow_exec

    def resolve(self, name: str, for_write: bool = False) -> Path:
        if not isinstance(name, str) or not name.strip():
            raise WorkspaceError("A nonempty relative path is required")
        candidate_name = Path(name)
        if candidate_name.is_absolute() or ".." in candidate_name.parts:
            raise WorkspaceError("Only paths relative to workspace are allowed")
        if any(p.casefold() in BLOCKED_PARTS for p in candidate_name.parts):
            raise WorkspaceError("This path is excluded")
        if candidate_name.name.casefold() in BLOCKED_FILES or candidate_name.name.casefold().startswith(".env.") or candidate_name.suffix.lower() in BLOCKED_SUFFIXES:
            raise WorkspaceError("Refusing secret or credential-like file")
        candidate = self.root / candidate_name
        current = self.root
        for component in candidate_name.parts:
            current = current / component
            if current.is_symlink():
                raise WorkspaceError("Symbolic links are not allowed")
        canonical = candidate.resolve(strict=False)
        if not canonical.is_relative_to(self.root):
            raise WorkspaceError("Path escapes workspace")
        if for_write and candidate.exists() and not candidate.is_file():
            raise WorkspaceError("Write target is not a regular file")
        return candidate

    def list_files(self, relative_dir: str = ".") -> dict:
        if relative_dir == ".":
            directory = self.root
        else:
            directory = self.resolve(relative_dir)
        if not directory.is_dir():
            raise WorkspaceError("Not a directory")
        # Do not enumerate contents of excluded directory roots.
        files = [p.relative_to(self.root).as_posix() for p in safe_walk(directory, limit=200)]
        return {"files": files, "truncated_at_200": len(files) >= 200}

    def read_file(self, path: str) -> dict:
        location = self.resolve(path)
        if not location.is_file():
            raise WorkspaceError("File not found")
        if location.stat().st_size > MAX_READ:
            raise WorkspaceError(f"File too large; cap is {MAX_READ} bytes")
        try:
            content = location.read_text(encoding="utf-8")
        except UnicodeError as exc:
            raise WorkspaceError("Binary or unsupported encoding") from exc
        return {"path": path, "content": content}

    def search_text(self, query: str) -> dict:
        if not query or len(query) > 200:
            raise WorkspaceError("Search query must be 1..200 characters")
        matches = []
        for path in safe_walk(self.root, limit=1200):
            try:
                if path.stat().st_size > MAX_READ:
                    continue
                rel = path.relative_to(self.root).as_posix()
                self.resolve(rel)
                with path.open("r", encoding="utf-8") as handle:
                    for number, line in enumerate(handle, 1):
                        if query.casefold() in line.casefold():
                            matches.append({"path": rel, "line": number, "text": line.rstrip()[:200]})
                            if len(matches) >= 50:
                                return {"matches": matches, "truncated": True}
            except (OSError, UnicodeError, WorkspaceError):
                continue
        return {"matches": matches, "truncated": False}

    def write_file(self, path: str, content: str) -> dict:
        location = self.resolve(path, for_write=True)
        if len(content.encode("utf-8")) > MAX_WRITE:
            raise WorkspaceError(f"Write exceeds {MAX_WRITE} bytes")
        if not self.approve_writes:
            print(f"\n[APPROVAL REQUIRED] Write {path} ({len(content)} characters)")
            old_text = ""
            if location.is_file() and location.stat().st_size <= MAX_READ:
                try:
                    old_text = location.read_text(encoding="utf-8")
                except UnicodeError as exc:
                    raise WorkspaceError("Cannot safely preview existing binary file") from exc
            preview = "".join(difflib.unified_diff(
                old_text.splitlines(keepends=True), content.splitlines(keepends=True),
                fromfile=f"a/{path}", tofile=f"b/{path}", n=3,
            ))
            if len(preview) > 16_000:
                raise WorkspaceError("Diff exceeds the safe interactive preview limit (16k characters); split the edit into smaller changes")
            print(preview or "(No content changes)")
            print("Approval writes the COMPLETE file contents shown in the diff above.")
            try:
                response = input("Allow this file write? [y/N] ").strip().lower()
            except EOFError:
                response = ""
            if response not in {"y", "yes"}:
                return {"path": path, "written": False, "reason": "Human declined"}
        if location.is_file() and location.stat().st_size > MAX_READ:
            raise WorkspaceError("Refusing overwrite of existing file larger than backup limit")
        old = location.read_bytes() if location.is_file() else None
        old_mode = stat.S_IMODE(location.stat().st_mode) if old is not None else None
        location.parent.mkdir(parents=True, exist_ok=True)
        # Snapshot and record changes so the user can recover even uncommitted edits.
        history = LocalHistory(self.root)
        try:
            entry = history.snapshot(path, old, content.encode("utf-8"))
        except HistoryError as exc:
            raise WorkspaceError(str(exc)) from exc
        descriptor, temp_name = tempfile.mkstemp(prefix=".polydev-write-", dir=location.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            if old_mode is not None:
                os.chmod(temp_name, old_mode)
            os.replace(temp_name, location)
            try:
                history.record(entry)
            except (OSError, ValueError):
                # Best-effort restoration; never silently report an untracked write.
                if old is None:
                    location.unlink(missing_ok=True)
                else:
                    restore_fd, restore_temp = tempfile.mkstemp(prefix=".polydev-restore-", dir=location.parent)
                    try:
                        with os.fdopen(restore_fd, "wb") as file:
                            file.write(old)
                        if old_mode is not None:
                            os.chmod(restore_temp, old_mode)
                        os.replace(restore_temp, location)
                    finally:
                        if os.path.exists(restore_temp):
                            os.unlink(restore_temp)
                raise WorkspaceError("Unable to record change history; attempted to restore original file")
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return {"path": path, "written": True, "bytes": len(content.encode("utf-8"))}

    def rollback_last(self, *, approve: bool = False) -> dict:
        try:
            return LocalHistory(self.root).rollback(self, approve=approve)
        except HistoryError as exc:
            raise WorkspaceError(str(exc)) from exc

    def write_history(self) -> dict:
        return {"events": [
            {key: item.get(key) for key in ("id", "path", "created_at", "rolled_back")}
            for item in LocalHistory(self.root).events()
        ]}

    def _command(self, argv: list[str], seconds: int = 90) -> dict:
        try:
            # A same-size Python edit within one filesystem timestamp tick can
            # otherwise load stale bytecode. Use a fresh cache prefix per check.
            with tempfile.TemporaryDirectory(prefix="polydev-pycache-") as cache:
                result = subprocess.run(argv, cwd=self.root, capture_output=True, text=True,
                                        errors="replace", timeout=seconds, shell=False,
                                        env={**{k: v for k, v in os.environ.items()
                                               if not any(term in k.upper() for term in
                                               ("PASSWORD", "SECRET", "TOKEN", "API_KEY", "PRIVATE_KEY"))},
                                             "GIT_OPTIONAL_LOCKS": "0", "PYTHONPYCACHEPREFIX": cache,
                                             "PYTHONDONTWRITEBYTECODE": "1"})
            return {"argv": argv, "exit_code": result.returncode,
                    "stdout": result.stdout[-MAX_RESULT:], "stderr": result.stderr[-MAX_RESULT:]}
        except FileNotFoundError:
            return {"argv": argv, "error": "Required tool is not installed or not on PATH"}
        except subprocess.TimeoutExpired:
            return {"argv": argv, "error": f"Timed out after {seconds} seconds"}

    def git_status(self) -> dict:
        return self._command(["git", "status", "--short", "--untracked-files=normal"], 15)

    def git_diff(self) -> dict:
        return self._command(["git", "--no-pager", "diff", "--no-ext-diff", "--no-textconv", "--", "."], 15)

    def run_check(self, name: str) -> dict:
        if name not in CHECKS:
            raise WorkspaceError(f"Unknown named check. Available: {', '.join(CHECKS)}")
        if not self.allow_exec:
            return {"name": name, "executed": False,
                    "reason": "Checks disabled. User must pass --allow-exec (trusted repos only)."}
        command = CHECKS[name]
        return {"name": name, "executed": True, **self._command(command)}
