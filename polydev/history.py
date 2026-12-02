"""Local, guarded backups for PolyDev writes; not a replacement for Git."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

MAX_HISTORY_BYTES = 300_000
_EVENT_ID = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class HistoryError(ValueError):
    pass


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _encode_records(records: list[dict]) -> bytes:
    payload = json.dumps(records, indent=2).encode("utf-8")
    if len(records) > 500 or len(payload) > MAX_HISTORY_BYTES:
        raise HistoryError("History full; use Git for long-term versioning")
    return payload


def _valid_record(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    event_id = entry.get("id")
    path = entry.get("path")
    before = entry.get("before_sha256")
    after = entry.get("after_sha256")
    if (
        not isinstance(event_id, str) or not _EVENT_ID.fullmatch(event_id)
        or not isinstance(path, str) or not path.strip()
        or not isinstance(after, str) or not _SHA256.fullmatch(after)
        or type(entry.get("rolled_back")) is not bool
        or "backup" not in entry or "before_sha256" not in entry
    ):
        return False
    if before is None:
        return entry["backup"] is None
    return (
        isinstance(before, str)
        and _SHA256.fullmatch(before) is not None
        and entry["backup"] == f"{event_id}.bak"
    )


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
        if not self.log.is_file() or self.log.stat().st_size > MAX_HISTORY_BYTES:
            raise HistoryError("History manifest must be a regular file within the size limit")
        try:
            events = json.loads(self.log.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise HistoryError("History manifest is corrupted") from exc
        if (
            not isinstance(events, list) or len(events) > 500
            or any(not _valid_record(entry) for entry in events)
            or len({entry["id"] for entry in events}) != len(events)
        ):
            raise HistoryError("Invalid history manifest")
        return events

    def _save(self, payload: bytes) -> None:
        self._check_state()
        self.folder.mkdir(exist_ok=True)
        descriptor, filename = tempfile.mkstemp(dir=self.folder, prefix=".history-")
        try:
            os.chmod(filename, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
            os.replace(filename, self.log)
        finally:
            if os.path.exists(filename):
                os.unlink(filename)

    def snapshot(self, path: str, old: bytes | None, new: bytes) -> dict:
        records = self.events()
        event_id = uuid.uuid4().hex
        backup = f"{event_id}.bak" if old is not None else None
        entry = {"id": event_id, "path": path, "backup": backup,
                 "before_sha256": digest(old) if old is not None else None,
                 "after_sha256": digest(new), "created_at": datetime.now(timezone.utc).isoformat(),
                 "rolled_back": False}
        _encode_records([*records, entry])
        if backup is not None:
            self.backups.mkdir(parents=True, exist_ok=True)
            loc = self.backups / backup
            # Exclusive, no accidental overwrite. Backups are private to current user.
            with os.fdopen(os.open(loc, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(old)
        return entry

    def record(self, entry: dict) -> None:
        data = self.events()
        data.append(entry)
        self._save(_encode_records(data))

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
        entry["rolled_back"] = True
        entry["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
        payload = _encode_records(records)
        # Preserve the event record and its backup for inspection.
        if original is None:
            location.unlink()
        else:
            mode = stat.S_IMODE(location.stat().st_mode)
            descriptor, filename = tempfile.mkstemp(prefix=".polydev-restore-", dir=location.parent)
            try:
                with os.fdopen(descriptor, "wb") as f:
                    f.write(original)
                os.chmod(filename, mode)
                os.replace(filename, location)
            finally:
                if os.path.exists(filename):
                    os.unlink(filename)
        self._save(payload)
        return {"restored": entry["path"], "previously_existed": original is not None,
                "event_id": entry["id"]}
