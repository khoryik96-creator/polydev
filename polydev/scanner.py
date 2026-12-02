"""Read-only repository inventory, with intentionally bounded traversal."""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

IGNORED_DIRS = {
    ".git", ".hg", ".svn", ".polydev", ".venv", "venv", "node_modules",
    "dist", "build", "target", "vendor", ".next", ".nuxt", ".turbo",
    "__pycache__", "coverage", ".pytest_cache", ".mypy_cache", ".gradle",
    ".ssh", ".aws", ".gnupg",
}
IGNORED_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", "credentials", "credentials.json"}
IGNORED_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore"}
EXT_LANG = {
    ".go": "Go", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
    ".mjs": "JavaScript", ".cjs": "JavaScript", ".html": "HTML",
    ".htm": "HTML", ".css": "CSS", ".scss": "CSS", ".sql": "SQL",
    ".rs": "Rust", ".java": "Java", ".cs": "C#", ".cpp": "C++",
    ".cc": "C++", ".c": "C", ".h": "C/C++", ".kt": "Kotlin",
    ".swift": "Swift", ".php": "PHP", ".rb": "Ruby", ".dart": "Dart",
    ".sh": "Shell", ".ps1": "PowerShell", ".vue": "Vue",
}
MAX_MANIFEST_BYTES = 200_000


def safe_walk(root: Path, limit: int = 2000):
    """Walk only normal files under root; never follow symlinks."""
    count = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        here = Path(directory)
        dirs[:] = sorted(d for d in dirs if d.casefold() not in IGNORED_DIRS and not (here / d).is_symlink())
        for name in sorted(files):
            if name.casefold() in IGNORED_NAMES or name.casefold().startswith(".env.") or Path(name).suffix.lower() in IGNORED_SUFFIXES:
                continue
            candidate = here / name
            if not candidate.is_file() or candidate.is_symlink():
                continue
            yield candidate
            count += 1
            if count >= limit:
                return


def inspect(root: Path) -> dict:
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Not a directory: {root}")
    files = list(safe_walk(root))
    langs = Counter(EXT_LANG.get(p.suffix.lower(), "Other") for p in files)
    langs.pop("Other", None)
    names = set(p.name for p in files)
    paths = [p.relative_to(root).as_posix() for p in files]
    frameworks = []
    package = root / "package.json"
    if package.is_file() and not package.is_symlink():
        try:
            with package.open("rb") as handle:
                raw = handle.read(MAX_MANIFEST_BYTES + 1)
            if len(raw) <= MAX_MANIFEST_BYTES:
                payload = json.loads(raw.decode("utf-8"))
                if isinstance(payload, dict):
                    deps = set()
                    for group in ("dependencies", "devDependencies"):
                        entries = payload.get(group)
                        if isinstance(entries, dict):
                            deps.update(entries)
                    frameworks.extend(deps.intersection({
                        "next", "react", "vue", "svelte", "vite", "express", "fastify",
                        "nestjs", "@nestjs/core", "prisma", "drizzle-orm", "tailwindcss",
                    }))
        except (ValueError, OSError, RecursionError):
            pass
    for marker, label in [("go.mod", "Go modules"), ("pyproject.toml", "Python packaging"),
                          ("requirements.txt", "Python requirements"), ("Dockerfile", "Docker"),
                          ("docker-compose.yml", "Docker Compose"), ("compose.yaml", "Docker Compose"),
                          ("Cargo.toml", "Cargo"), ("pom.xml", "Maven"), ("build.gradle", "Gradle")]:
        if marker in names:
            frameworks.append(label)
    return {
        "root": str(root),
        "file_count_examined": len(files),
        "truncated_at_2000_files": len(files) >= 2000,
        "languages_by_file_count": dict(langs.most_common()),
        "markers": sorted(set(frameworks)),
        "example_files": paths[:80],
        "primary_specialties": ["Go", "TypeScript", "Python"],
    }
