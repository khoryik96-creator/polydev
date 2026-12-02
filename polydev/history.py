"""Local, guarded backups for PolyDev writes; not a replacement for Git."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path


class HistoryError(ValueError):
    pass


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class LocalHistory:
    def __init__(self, root: Path):
        self.root = Path(root).resolve(strict=True)
        self.folder = self.root / ".polydev"
        self.backups = self.folder / "backups"
        self.log = self.folder / "write_history.json"

    def _check_state(self):
        for directory in (self.folder, self.backups):
            if directory.is_symlink():
                raise HistoryError("Symlinked PolyDev state directory is not allowed")
        if self.log.is_symlink():
            raise HistoryError("Symlinked history manifest is not allowed")

    def events(self) -> list[dict]:
        self._check_state()
        if not self.log.exists():
            return []
        if self.log.stat().st_size > 300_000:
            raise HistoryError("History manifest is unexpectedly large")
        try:
            events = json.loads(self.log.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise HistoryError("History manifest is corrupted") from exc
        if not isinstance(events, list) or len(events) > 500:
            raise HistoryError("Invalid history manifest")
        return events

    def _save(self, records: list[dict]) -> None:
        self._check_state()
        self.folder.mkdir(exist_ok=True)
        descriptor, filename = tempfile.mkstemp(dir=self.folder, prefix=".history-")
        try:
            os.chmod(filename, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(records, handle, indent=2)
            os.replace(filename, self.log)
        finally:
            if os.path.exists(filename):
                os.unlink(filename)

    def snapshot(self, path: str, old: bytes | None, new: bytes) -> dict:
        self._check_state()
        if len(self.events()) >= 500:
            raise HistoryError("History full; use Git for long-term versioning")
        self.backups.mkdir(parents=True, exist_ok=True)
        event_id = uuid.uuid4().hex
        backup = None
        if old is not None:
            backup = f"{event_id}.bak"
            loc = self.backups / backup
            # Exclusive, no accidental overwrite. Backups are private to current user.
            with os.fdopen(os.open(loc, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(old)
        return {"id": event_id, "path": path, "backup": backup,
                "before_sha256": digest(old) if old is not None else None,
                "after_sha256": digest(new), "created_at": datetime.now(timezone.utc).isoformat(),
                "rolled_back": False}

    def record(self, entry: dict) -> None:
        data = self.events()
        data.append(entry)
        self._save(data)

    def rollback(self, workspace, *, approve: bool = False) -> dict:
        """Restore latest pending PolyDev write if unchanged since it was written.

        `workspace` is a Workspace so the same path validation is applied.
        """
        records = self.events()
        pending = [item for item in records if not item.get("rolled_back")]
        if not pending:
            raise HistoryError("No PolyDev writes to roll back")
        entry = pending[-1]
        location = workspace.resolve(entry["path"], for_write=True)
        current = location.read_bytes() if location.exists() else None
        if current is None or digest(current) != entry["after_sha256"]:
            raise HistoryError("File changed since PolyDev wrote it; refusing to overwrite external edits")
        if not approve:
            raise HistoryError("Rollback requires explicit --approve-rollback")
        original = None
        if entry["backup"] is not None:
            backup = self.backups / entry["backup"]
            if backup.is_symlink() or not backup.is_file():
                raise HistoryError("Missing or symlinked backup")
            original = backup.read_bytes()
            if digest(original) != entry["before_sha256"]:
                raise HistoryError("Backup checksum does not match")
        # Preserve event record with logical rollback while preserving backups.
        if original is None:
            location.unlink()
        else:
            descriptor, filename = tempfile.mkstemp(prefix=".polydev-restore-", dir=location.parent)
            try:
                with os.fdopen(descriptor, "wb") as f:
                    f.write(original)
                os.replace(filename, location)
            finally:
                if os.path.exists(filename):
                    os.unlink(filename)
        entry["rolled_back"] = True
        entry["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
        self._save(records)
        return {"restored": entry["path"], "previously_existed": original is not None,
                "event_id": entry["id"]}
