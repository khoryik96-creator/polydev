"""Optional, bounded persistence for local syntax index metadata."""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from .scanner import IGNORED_DIRS, IGNORED_NAMES, IGNORED_SUFFIXES
from .workspace import MAX_READ

MAX_CACHE_BYTES = 8_000_000
MAX_FILES = 2_000
MAX_ENTRIES_PER_FILE = 2_000
_VERSION = 1
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_LANGUAGES = {".py": "Python", ".go": "Go", ".ts": "TypeScript", ".tsx": "TypeScript"}
_KINDS = {
    "Python": {"class", "function", "import", "import_member", "method"},
    "Go": {"function", "import", "method", "type"},
    "TypeScript": {"class", "enum", "function", "import", "interface", "method", "namespace", "type"},
}
_ENTRY_FIELDS = {"language", "path", "kind", "name", "line", "end_line"}


def _json_bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _safe_location(path: Path, expected_kind: int) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    return (
        stat.S_IFMT(info.st_mode) == expected_kind
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _language(path: str) -> str | None:
    if not isinstance(path, str) or not path.isprintable() or len(path.encode("utf-8")) > 1_024:
        return None
    relative = PurePosixPath(path)
    if (
        relative.is_absolute() or relative.as_posix() != path or "\\" in path or PureWindowsPath(path).drive
        or ".." in relative.parts or any(part.casefold() in IGNORED_DIRS for part in relative.parts)
        or relative.name.casefold() in IGNORED_NAMES or relative.name.casefold().startswith(".env.")
        or relative.suffix.lower() in IGNORED_SUFFIXES
    ):
        return None
    return _LANGUAGES.get(relative.suffix.lower())


def _valid_entry(entry: object, path: str, language: str) -> bool:
    return (
        isinstance(entry, dict) and entry.keys() == _ENTRY_FIELDS
        and entry["language"] == language and entry["path"] == path
        and isinstance(entry["kind"], str) and entry["kind"] in _KINDS[language]
        and isinstance(entry["name"], str) and 1 <= len(entry["name"]) <= 256
        and entry["name"].isprintable()
        and type(entry["line"]) is int and type(entry["end_line"]) is int
        and 1 <= entry["line"] <= entry["end_line"] <= MAX_READ + 1
    )


def _valid_record(path: str, record: object) -> bool:
    language = _language(path)
    return (
        language is not None and isinstance(record, dict) and record.keys() == {"fingerprint", "entries"}
        and isinstance(record["fingerprint"], str) and _FINGERPRINT.fullmatch(record["fingerprint"]) is not None
        and isinstance(record["entries"], list) and len(record["entries"]) <= MAX_ENTRIES_PER_FILE
        and all(_valid_entry(entry, path, language) for entry in record["entries"])
    )


class IndexCache:
    """Cache exact source fingerprints for one scan, saving only explicitly."""

    def __init__(self, root: Path):
        self._directory = Path(root).resolve() / ".polydev"
        self._path = self._directory / "index.json"
        self._loaded = self._load()
        self._used: dict[str, tuple[int, dict]] = {}
        self._used_bytes = len(_json_bytes({"version": _VERSION, "files": {}}))

    def _safe_paths(self) -> bool:
        return _safe_location(self._directory, stat.S_IFDIR) and _safe_location(self._path, stat.S_IFREG)

    def _load(self) -> dict:
        try:
            if not self._safe_paths():
                return {}
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            descriptor = os.open(self._path, flags | getattr(os, "O_BINARY", 0))
            with os.fdopen(descriptor, "rb") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_CACHE_BYTES:
                    return {}
                raw = handle.read(MAX_CACHE_BYTES + 1)
            if len(raw) <= MAX_CACHE_BYTES:
                document = json.loads(raw.decode("utf-8"))
                if (
                    isinstance(document, dict) and document.keys() == {"version", "files"}
                    and type(document["version"]) is int and document["version"] == _VERSION
                    and isinstance(document["files"], dict) and len(document["files"]) <= MAX_FILES
                    and all(_valid_record(path, record) for path, record in document["files"].items())
                ):
                    return document["files"]
        except (OSError, ValueError, RecursionError):
            pass
        return {}

    def _remember(self, path: str, record: dict) -> None:
        prior = self._used.get(path)
        if prior is None and len(self._used) >= MAX_FILES:
            return
        size = len(_json_bytes({path: record}))
        total = self._used_bytes + size - (prior[0] if prior is not None else 0)
        # Counting the outer braces for each record also covers its comma separator.
        if total <= MAX_CACHE_BYTES:
            self._used[path] = (size, record)
            self._used_bytes = total

    def get(self, path: str, fingerprint: str) -> list[dict] | None:
        if not isinstance(path, str) or not isinstance(fingerprint, str):
            return None
        used = self._used.get(path)
        record = used[1] if used is not None else self._loaded.get(path)
        if record is None or record["fingerprint"] != fingerprint:
            return None
        if used is None:
            self._remember(path, record)
        return [entry.copy() for entry in record["entries"]]

    def put(self, path: str, fingerprint: str, entries: list[dict]) -> None:
        record = {"fingerprint": fingerprint, "entries": entries}
        if _valid_record(path, record):
            record["entries"] = [entry.copy() for entry in entries]
            self._remember(path, record)

    def save(self) -> bool:
        """Atomically replace the cache with the records retained in this scan."""
        temporary = None
        try:
            if not self._safe_paths():
                return False
            payload = _json_bytes({
                "version": _VERSION,
                "files": {path: record for path, (_, record) in self._used.items()},
            })
            if len(payload) > MAX_CACHE_BYTES:
                return False
            self._directory.mkdir(mode=0o700, exist_ok=True)
            if not self._safe_paths():
                return False
            descriptor, temporary = tempfile.mkstemp(prefix=".index-", dir=self._directory)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
            if not self._safe_paths():
                return False
            os.replace(temporary, self._path)
            return True
        except OSError:
            return False
        finally:
            if temporary is not None:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass
