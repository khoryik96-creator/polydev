"""Bounded, local syntax indexing for Python, Go, and TypeScript."""
from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from heapq import nsmallest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING

from .index_graph import MAX_IMPORTS, build_graph, impact_report
from .scanner import safe_walk
from .workspace import MAX_READ, Workspace, WorkspaceError

if TYPE_CHECKING:
    from tree_sitter import Node, Parser

    from .index_cache import IndexCache

MAX_FILES = 2000
MAX_BYTES = 16_000_000
MAX_RESULTS = 500
MAX_IMPACT_PATHS = 50
# Bump when syntax extraction changes so old entries are parsed again.
_SYNTAX_VERSION = 2
LANGUAGES = {".py": "Python", ".go": "Go", ".ts": "TypeScript", ".tsx": "TypeScript"}

_GO_SYMBOLS = {
    "function_declaration": "function", "method_declaration": "method", "method_elem": "method",
    "type_spec": "type", "type_alias": "type",
}
_TS_SYMBOLS = {
    "function_declaration": "function", "generator_function_declaration": "function",
    "function_signature": "function", "class_declaration": "class", "abstract_class_declaration": "class",
    "interface_declaration": "interface", "type_alias_declaration": "type",
    "enum_declaration": "enum", "method_definition": "method", "method_signature": "method",
    "abstract_method_signature": "method", "internal_module": "namespace",
}
_IDENTIFIERS = {
    "identifier", "type_identifier", "field_identifier", "property_identifier", "private_property_identifier",
}


@dataclass(frozen=True)
class _Entry:
    language: str
    path: str
    kind: str
    name: str
    line: int
    end_line: int


@dataclass
class _Stats:
    examined_files: int = 0
    indexed_files: int = 0
    parse_errors: int = 0
    read_errors: int = 0
    oversized_files: int = 0
    scan_truncated: bool = False
    unavailable_languages: set[str] = field(default_factory=set)
    cache_hits: int = 0
    cache_misses: int = 0


@dataclass
class _Dependencies:
    source_paths: set[str] = field(default_factory=set)
    indexed_paths: set[str] = field(default_factory=set)
    go_module_paths: list[str] = field(default_factory=list)
    imports: set[tuple[str, str, str]] = field(default_factory=set)
    member_imports: set[tuple[str, str, str]] = field(default_factory=set)

    def add_import(self, entry: _Entry) -> None:
        # Keep one extra fact so the graph can detect the computation limit.
        if len(self.imports) + len(self.member_imports) <= MAX_IMPORTS:
            facts = self.member_imports if entry.kind == "import_member" else self.imports
            facts.add((entry.language, entry.path, entry.name))


def _qualified(scope: str, name: str) -> str:
    return f"{scope}.{name}" if scope else name


def _python_entries(source: bytes, path: str) -> Iterator[_Entry]:
    tree = ast.parse(source)
    pending: list[tuple[ast.AST, str, bool]] = [(tree, "", False)]
    while pending:
        node, scope, in_class = pending.pop()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "method" if in_class else "function"
            scope = _qualified(scope, node.name)
            yield _Entry("Python", path, kind, scope, node.lineno, node.end_lineno or node.lineno)
            in_class = kind == "class"
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module:
                module = "." * node.level + node.module
                names = [module]
                for imported in node.names:
                    if imported.name != "*":
                        yield _Entry(
                            "Python", path, "import_member", f"{module}.{imported.name}",
                            node.lineno, node.end_lineno or node.lineno,
                        )
            else:
                prefix = "." * node.level if isinstance(node, ast.ImportFrom) else ""
                names = [prefix + imported.name for imported in node.names]
                if prefix:
                    yield _Entry("Python", path, "import_member", prefix, node.lineno, node.end_lineno or node.lineno)
            for name in names:
                yield _Entry("Python", path, "import", name, node.lineno, node.end_lineno or node.lineno)
        pending.extend((child, scope, in_class) for child in ast.iter_child_nodes(node))


def _new_parser(suffix: str) -> Parser | None:
    try:
        from tree_sitter import Language, Parser
        if suffix == ".go":
            from tree_sitter_go import language
        elif suffix == ".tsx":
            from tree_sitter_typescript import language_tsx as language
        else:
            from tree_sitter_typescript import language_typescript as language
    except ImportError:
        return None
    return Parser(Language(language()))


def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8")


def _namespace_name(source: bytes, node: Node) -> str:
    parts = []
    while node.type in {"nested_identifier", "member_expression"}:
        parent = node.child_by_field_name("object")
        child = node.child_by_field_name("property")
        if parent is None or child is None or child.type not in _IDENTIFIERS:
            return ""
        parts.append(_text(source, child))
        node = parent
    if node.type not in _IDENTIFIERS:
        return ""
    parts.append(_text(source, node))
    return ".".join(reversed(parts))


def _receiver(source: bytes, node: Node) -> str:
    receiver = node.child_by_field_name("receiver")
    if receiver is None or not receiver.named_children:
        return ""
    node = receiver.named_children[0].child_by_field_name("type")
    if node is not None and node.type == "pointer_type":
        node = node.named_child(0)
    if node is not None and node.type == "generic_type":
        node = node.child_by_field_name("type")
    if node is not None and node.type in _IDENTIFIERS:
        return _text(source, node)
    return ""


def _tree_entries(source: bytes, path: str, language: str, parser: Parser) -> Iterator[_Entry]:
    root = parser.parse(source).root_node
    if root.has_error:
        raise SyntaxError("Source parser reported a syntax error")
    is_go = language == "Go"
    kinds = _GO_SYMBOLS if is_go else _TS_SYMBOLS
    pending = [(root, "")]
    while pending:
        node, scope = pending.pop()
        name = None
        kind = kinds.get(node.type)
        name_node = node.child_by_field_name("name") if kind else None
        if node.type == "import_spec" and is_go:
            kind, name_node = "import", node.child_by_field_name("path")
        elif node.type in {"import_statement", "import_require_clause", "export_statement"} and not is_go:
            kind, name_node = "import", node.child_by_field_name("source")
        elif node.type in {"variable_declarator", "public_field_definition"} and not is_go:
            value = node.child_by_field_name("value")
            if value is not None and value.type in {"arrow_function", "function_expression", "generator_function"}:
                kind = "method" if node.type == "public_field_definition" else "function"
                name_node = node.child_by_field_name("name")
        if name_node is not None and kind:
            if kind == "import":
                name = _text(source, name_node)[1:-1]
            elif kind == "namespace":
                namespace = _namespace_name(source, name_node)
                if namespace:
                    name = scope = _qualified(scope, namespace)
            elif name_node.type in _IDENTIFIERS:
                parent = _receiver(source, node) if node.type == "method_declaration" and is_go else scope
                name = _qualified(parent, _text(source, name_node))
                scope = name
            if name:
                first = node.start_point.row + 1
                last = node.end_point.row + bool(node.end_point.column)
                yield _Entry(language, path, kind, name, first, max(first, last))
        pending.extend((child, scope) for child in node.named_children)


def _parser_version(suffix: str) -> str | None:
    if suffix == ".py":
        return f"{sys.implementation.name}:{sys.version}"
    grammar = "tree-sitter-go" if suffix == ".go" else "tree-sitter-typescript"
    try:
        return f"{version('tree-sitter')}:{version(grammar)}"
    except PackageNotFoundError:
        # A parser imported from an unpackaged source has no reliable version.
        return None


def _parse_entries(source: bytes, path: str, language: str, parser: Parser | None) -> list[_Entry]:
    if parser is None:
        entries = _python_entries(source, path)
    else:
        source.decode("utf-8")
        entries = _tree_entries(source, path, language, parser)
    return [entry for entry in entries if 1 <= len(entry.name) <= 256 and entry.name.isprintable()]


def _entries(
    workspace: Workspace,
    stats: _Stats,
    cache: IndexCache | None,
    dependencies: _Dependencies | None,
) -> Iterator[_Entry]:
    parsers: dict[str, Parser | None] = {}
    parser_versions: dict[str, str | None] = {}
    remaining_bytes = MAX_BYTES
    for candidate in safe_walk(workspace.root, limit=MAX_FILES + 1):
        if stats.examined_files == MAX_FILES:
            stats.scan_truncated = True
            return
        stats.examined_files += 1
        suffix = candidate.suffix.lower()
        path = candidate.relative_to(workspace.root).as_posix()
        if dependencies is not None and candidate.name == "go.mod":
            dependencies.go_module_paths.append(path)
        if suffix not in LANGUAGES:
            continue
        try:
            location = workspace.resolve(path)
        except WorkspaceError:
            continue
        if dependencies is not None:
            dependencies.source_paths.add(path)
        language = LANGUAGES[suffix]
        parser = None
        if suffix != ".py":
            if suffix not in parsers:
                parsers[suffix] = _new_parser(suffix)
            parser = parsers[suffix]
            if parser is None:
                stats.unavailable_languages.add(language)
                continue
        try:
            with location.open("rb") as source_file:
                source = source_file.read(min(MAX_READ, remaining_bytes) + 1)
        except OSError:
            stats.read_errors += 1
            continue
        if len(source) > remaining_bytes:
            stats.scan_truncated = True
            return
        remaining_bytes -= len(source)
        if len(source) > MAX_READ:
            stats.oversized_files += 1
            continue
        fingerprint = None
        cached = None
        if cache is not None:
            if suffix not in parser_versions:
                parser_versions[suffix] = _parser_version(suffix)
            parser_version = parser_versions[suffix]
            if parser_version is not None:
                header = f"{_SYNTAX_VERSION}:{suffix}:{parser_version}\0".encode()
                fingerprint = sha256(header + source).hexdigest()
                cached = cache.get(path, fingerprint)
        if cached is not None:
            stats.cache_hits += 1
            entries = [_Entry(**entry) for entry in cached]
        else:
            if cache is not None:
                stats.cache_misses += 1
            try:
                entries = _parse_entries(source, path, language, parser)
            except (SyntaxError, UnicodeError, RecursionError):
                stats.parse_errors += 1
                continue
            if cache is not None and fingerprint is not None:
                cache.put(path, fingerprint, [asdict(entry) for entry in entries])
        stats.indexed_files += 1
        if dependencies is not None:
            dependencies.indexed_paths.add(path)
            for entry in entries:
                if entry.kind in {"import", "import_member"}:
                    dependencies.add_import(entry)
        yield from (entry for entry in entries if entry.kind != "import_member")


def _match(entry: _Entry, query: str) -> int | None:
    name = entry.name.casefold()
    if not query or name == query:
        return 0
    if name.rsplit(".", 1)[-1] == query:
        return 1
    if name.startswith(query):
        return 2
    if query in name:
        return 3
    if query in entry.path.casefold():
        return 4
    return None


def build_index(
    root: Path,
    *,
    query: str | None = None,
    limit: int = 100,
    dependencies: bool = False,
    impact_paths: list[str] | None = None,
    use_cache: bool = False,
) -> dict:
    """Index local syntax and optionally resolve dependencies and affected files."""
    if not 1 <= limit <= MAX_RESULTS:
        raise ValueError(f"Index result limit must be 1..{MAX_RESULTS}")
    if query is not None and not 1 <= len(query.strip()) <= 200:
        raise ValueError("Index query must be 1..200 characters")
    folded_query = query.strip().casefold() if query is not None else ""
    workspace = Workspace(root)
    if impact_paths and len(impact_paths) > MAX_IMPACT_PATHS:
        raise ValueError(f"Provide at most {MAX_IMPACT_PATHS} changed paths")
    changed = sorted({workspace.resolve(path).relative_to(workspace.root).as_posix() for path in impact_paths or []})
    if "." in changed:
        raise ValueError("Changed paths must identify files relative to the repository root")
    stats = _Stats()
    dependency_scan = _Dependencies() if dependencies or changed else None
    cache = None
    if use_cache:
        from .index_cache import IndexCache

        cache = IndexCache(workspace.root)
    matches = 0

    def ranked_entries():
        nonlocal matches
        for entry in _entries(workspace, stats, cache, dependency_scan):
            score = _match(entry, folded_query)
            if score is not None:
                matches += 1
                yield (score, entry.path, entry.line, entry.name, entry.kind), entry

    entries = [asdict(entry) for _, entry in nsmallest(limit, ranked_entries(), key=lambda item: item[0])]
    report = {
        "root": str(workspace.root),
        "entries": entries,
        "examined_files": stats.examined_files,
        "indexed_files": stats.indexed_files,
        "parse_errors": stats.parse_errors,
        "read_errors": stats.read_errors,
        "oversized_files": stats.oversized_files,
        "unavailable_languages": sorted(stats.unavailable_languages),
        "scan_truncated": stats.scan_truncated,
        "matches": matches,
        "results_truncated": matches > limit,
    }
    if cache is not None:
        report["cache"] = {"hits": stats.cache_hits, "misses": stats.cache_misses, "saved": cache.save()}
    if dependency_scan is not None:
        from .index_dependencies import DependencyResolver

        resolver = DependencyResolver(workspace, dependency_scan.source_paths, dependency_scan.go_module_paths)
        graph, reverse = build_graph(
            resolver, sorted(dependency_scan.imports), limit=limit,
            member_imports=sorted(dependency_scan.member_imports),
        )
        graph["coverage_limited"] = bool(
            graph["truncated"] or stats.scan_truncated or stats.parse_errors
            or stats.read_errors or stats.oversized_files or stats.unavailable_languages
        )
        report["dependencies"] = graph
        if changed:
            impact = impact_report(reverse, changed, dependency_scan.indexed_paths, limit=limit)
            impact["coverage_limited"] = graph["coverage_limited"] or bool(impact["unindexed_paths"])
            report["impact"] = impact
    return report
