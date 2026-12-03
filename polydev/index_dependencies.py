"""Resolve static import names against a bounded inventory of local source."""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterator
from pathlib import PurePosixPath

from .workspace import Workspace, WorkspaceError

_MAX_MODULE_BYTES = 32_000
_MODULE_LINE = re.compile(r'\s*module[ \t]+(?:"([^"]+)"|([^"\s]+))\s*(?://.*)?')
_GO_IMPORT = re.compile(r"[A-Za-z0-9._~/-]+")
_TS_SUFFIXES = (".ts", ".tsx", ".d.ts")
_SOURCES = {
    "Python": {".py"},
    "Go": {".go"},
    "TypeScript": {".ts", ".tsx"},
}


def _path_parts(name: str) -> tuple[str, ...] | None:
    path = PurePosixPath(name)
    if (
        not path.parts or path.is_absolute() or ".." in path.parts
        or path.as_posix() != name or "\\" in name or ":" in name or not name.isprintable()
    ):
        return None
    return path.parts


def _go_import_parts(name: str) -> tuple[str, ...] | None:
    if _GO_IMPORT.fullmatch(name) is None:
        return None
    parts = tuple(name.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return parts


def _read_go_module(workspace: Workspace, name: str) -> tuple[str, ...] | None:
    try:
        location = workspace.resolve(name)
        if not location.is_file():
            return None
        with location.open("rb") as handle:
            data = handle.read(_MAX_MODULE_BYTES + 1)
        if len(data) > _MAX_MODULE_BYTES:
            return None
        lines = data.decode("utf-8").splitlines()
    except (OSError, UnicodeError, WorkspaceError):
        return None

    directives = [line for line in lines if line.lstrip().split(None, 1)[:1] == ["module"]]
    if len(directives) != 1:
        return None
    match = _MODULE_LINE.fullmatch(directives[0])
    if match is None:
        return None
    return _go_import_parts(match[1] or match[2])


def _ancestors(parts: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    for offset in range(len(parts), -1, -1):
        yield parts[:offset]


def _ts_relative_parts(
    directory: tuple[str, ...], specifier: str,
) -> tuple[str, ...] | None:
    if specifier not in {".", ".."} and not specifier.startswith(("./", "../")):
        return None
    if any(character in specifier for character in "\\:?#") or not specifier.isprintable():
        return None
    relative = specifier.removesuffix("/").split("/")
    result = list(directory)
    for part in relative:
        if part == "..":
            if not result:
                return None
            result.pop()
        elif part and part != ".":
            result.append(part)
        elif not part:
            return None
    return tuple(result)


class DependencyResolver:
    """Find local source candidates without loading code or build configuration."""

    def __init__(
        self, workspace: Workspace, source_paths: Collection[str], go_module_paths: Collection[str],
    ):
        self._sources = {
            parts: path for path in source_paths if (parts := _path_parts(path)) is not None
        }
        self._module_boundaries: set[tuple[str, ...]] = set()
        self._module_dirs: dict[tuple[str, ...], list[tuple[str, ...]]] = defaultdict(list)
        self._go_files: dict[tuple[str, ...], list[str]] = defaultdict(list)
        for path in sorted(set(go_module_paths)):
            parts = _path_parts(path)
            if parts is None or parts[-1] != "go.mod":
                continue
            directory = parts[:-1]
            module = _read_go_module(workspace, path)
            self._module_boundaries.add(directory)
            if module is not None:
                self._module_dirs[module].append(directory)
        for parts, path in self._sources.items():
            file = parts[-1]
            if file.endswith(".go") and not file.endswith("_test.go") and not file.startswith((".", "_")):
                self._go_files[parts[:-1]].append(path)

    def resolve(self, language: str, importer: str, specifier: str) -> tuple[str, ...]:
        """Return sorted indexed source paths for an unambiguous local import."""
        parts = _path_parts(importer)
        if parts is None or parts not in self._sources:
            return ()
        if PurePosixPath(importer).suffix.lower() not in _SOURCES.get(language, ()):
            return ()
        if not 1 <= len(specifier) <= 256:
            return ()
        if language == "Python":
            return self._python(parts[:-1], specifier)
        if language == "Go":
            return self._go(specifier)
        return self._typescript(parts[:-1], specifier)

    def _source_root(self, directory: tuple[str, ...]) -> tuple[str, ...]:
        return next(
            (
                ancestor for ancestor in _ancestors(directory)
                if ancestor and ancestor[-1] == "src"
                and (*ancestor, "__init__.py") not in self._sources
            ),
            (),
        )

    def _python_matches(
        self, root: tuple[str, ...], name: tuple[str, ...],
    ) -> set[tuple[str, ...]]:
        for offset in range(1, len(name)):
            prefix = root + name[:offset]
            if (*prefix[:-1], prefix[-1] + ".py") in self._sources and (
                *prefix, "__init__.py",
            ) not in self._sources:
                return set()
        target = root + name
        options = {(*target, "__init__.py")}
        if name:
            options.add((*target[:-1], target[-1] + ".py"))
        return options.intersection(self._sources)

    def _python(self, directory: tuple[str, ...], specifier: str) -> tuple[str, ...]:
        name = specifier.lstrip(".")
        level = len(specifier) - len(name)
        names = tuple(name.split(".")) if name and not (level and name == "*") else ()
        if (not names and not level) or any(not part.isidentifier() for part in names):
            return ()
        project_src = self._source_root(directory)
        if level:
            if level > len(directory) - len(project_src):
                return ()
            roots = (directory[:len(directory) - level + 1],)
        else:
            roots = {(), ("src",), project_src}
            for offset in range(1, len(names)):
                prefix = names[:offset]
                owners = {root for root in roots if self._python_matches(root, prefix)}
                if len(owners) > 1:
                    return ()
                if owners:
                    roots = owners
        matches = [(root, match) for root in roots for match in self._python_matches(root, names)]
        if len(matches) != 1:
            return ()
        root, target = matches[0]
        source_root = project_src if level else root
        initializers = {
            (*parent, "__init__.py") for parent in _ancestors(target[:-1])
            if len(parent) > len(source_root)
        }
        paths = initializers.intersection(self._sources) | {target}
        return tuple(sorted(self._sources[path] for path in paths))

    def _go(self, specifier: str) -> tuple[str, ...]:
        name = _go_import_parts(specifier)
        if name is None:
            return ()
        matches = []
        for prefix in _ancestors(name):
            modules = self._module_dirs.get(prefix, [])
            if len(modules) > 1:
                return ()
            if not modules:
                continue
            module_dir = modules[0]
            target = module_dir + name[len(prefix):]
            if not self._go_files.get(target):
                continue
            nearest_module = next((path for path in _ancestors(target) if path in self._module_boundaries), None)
            if nearest_module == module_dir:
                matches.append(target)
        return tuple(sorted(self._go_files[matches[0]])) if len(matches) == 1 else ()

    def _typescript(self, directory: tuple[str, ...], specifier: str) -> tuple[str, ...]:
        target = _ts_relative_parts(directory, specifier)
        if target is None:
            return ()
        if not target or specifier.endswith(("/", "/.", "/..")) or specifier in {".", ".."}:
            return self._unique({(*target, "index" + suffix) for suffix in _TS_SUFFIXES})
        filename = target[-1]
        if filename.endswith((".ts", ".tsx")):
            return self._unique({target})
        if filename.endswith(".js"):
            return self._unique({(*target[:-1], filename[:-3] + suffix) for suffix in _TS_SUFFIXES})
        if filename.endswith(".jsx"):
            return self._unique({(*target[:-1], filename[:-4] + ".tsx")})
        if filename.endswith((".cjs", ".mjs", ".cts", ".mts")):
            return ()
        options = {(*target[:-1], filename + suffix) for suffix in _TS_SUFFIXES}
        options.update((*target, "index" + suffix) for suffix in _TS_SUFFIXES)
        return self._unique(options)

    def _unique(self, options: set[tuple[str, ...]]) -> tuple[str, ...]:
        matches = options.intersection(self._sources)
        return (self._sources[matches.pop()],) if len(matches) == 1 else ()
