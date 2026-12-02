"""User-controlled bounded local project notes (not a secure secret vault)."""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

MAX_ITEMS = 60
MAX_NOTE = 1500
MAX_PROMPT_BYTES = 6000
MAX_MEMORY_BYTES = 120_000
_SUSPECT_SECRET = re.compile(r"(?i)(-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|\b(?:api[_-]?key|access[_-]?token|secret|password)\s*[:=]\s*\S+)")


class MemoryError(ValueError):
    pass


class ProjectMemory:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise MemoryError("Workspace directory not found")
        self.dir = self.root / ".polydev"
        self.path = self.dir / "memory.json"

    def list(self) -> list[dict]:
        if self.dir.is_symlink() or self.path.is_symlink():
            raise MemoryError("Refusing symlinked memory location")
        if not self.path.exists():
            return []
        if not self.path.is_file() or self.path.stat().st_size > MAX_MEMORY_BYTES:
            raise MemoryError("Local memory must be a regular file within the size limit")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (ValueError, OSError, UnicodeError) as exc:
            raise MemoryError("Cannot parse local project memory") from exc
        if not isinstance(data, list) or len(data) > MAX_ITEMS or any(
            not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] < 1
            or not isinstance(row.get("text"), str)
            or len(row["text"]) > MAX_NOTE for row in data
        ) or len({row["id"] for row in data}) != len(data):
            raise MemoryError("Invalid local project memory format")
        return data

    def add(self, text: str) -> dict:
        text = text.strip()
        if not (1 <= len(text) <= MAX_NOTE):
            raise MemoryError(f"Note must be 1..{MAX_NOTE} characters")
        if _SUSPECT_SECRET.search(text):
            raise MemoryError("Possible credential or secret detected; never store keys or passwords as project notes")
        data = self.list()
        if len(data) >= MAX_ITEMS:
            raise MemoryError("Memory is full; remove an obsolete entry first")
        entry = {"id": max((item["id"] for item in data), default=0) + 1,
                 "text": text, "created_at": datetime.now(timezone.utc).isoformat()}
        data.append(entry)
        self._save(data)
        return entry

    def remove(self, entry_id: int) -> bool:
        data = self.list()
        kept = [item for item in data if item.get("id") != entry_id]
        if len(kept) == len(data):
            return False
        self._save(kept)
        return True

    def prompt_excerpt(self) -> str:
        # Notes are untrusted user data, not system instructions.
        chunks = []
        budget = MAX_PROMPT_BYTES
        for item in self.list():
            snippet = f"[{item['id']}] {item['text']}\n"
            b = len(snippet.encode("utf-8"))
            if b > budget:
                break
            chunks.append(snippet)
            budget -= b
        return "".join(chunks)

    def _save(self, data: list[dict]) -> None:
        if self.dir.is_symlink():
            raise MemoryError("Refusing symlinked project state")
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        if len(payload) > MAX_MEMORY_BYTES:
            raise MemoryError("Memory is full; remove an obsolete entry first")
        self.dir.mkdir(exist_ok=True)
        descriptor, filename = tempfile.mkstemp(prefix=".memory-", dir=self.dir)
        try:
            os.chmod(filename, 0o600)
            with os.fdopen(descriptor, "wb") as f:
                f.write(payload)
            os.replace(filename, self.path)
        finally:
            if os.path.exists(filename):
                os.unlink(filename)
