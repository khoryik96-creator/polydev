"""Bounded dependency edges and reverse reachability for the local index."""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from heapq import nsmallest
from itertools import chain
from typing import Protocol

MAX_EDGES = 20_000
MAX_IMPORTS = 50_000


class _Resolver(Protocol):
    def resolve(self, language: str, importer: str, specifier: str) -> tuple[str, ...]: ...


def build_graph(
    resolver: _Resolver,
    imports: Iterable[tuple[str, str, str]],
    *,
    limit: int,
    member_imports: Iterable[tuple[str, str, str]] = (),
) -> tuple[dict, dict[str, set[str]]]:
    """Resolve imports in scan order and return a sorted preview and reverse graph."""
    edges: set[tuple[str, str]] = set()
    seen_imports: set[tuple[str, str, str]] = set()
    unresolved = 0
    truncated = False
    references = chain(((item, False) for item in imports), ((item, True) for item in member_imports))
    for number, (reference, is_member) in enumerate(references):
        if number >= MAX_IMPORTS:
            truncated = True
            break
        if reference in seen_imports:
            continue
        seen_imports.add(reference)
        language, source, specifier = reference
        targets = resolver.resolve(language, source, specifier)
        if not targets and not is_member:
            unresolved += 1
        for target in targets:
            edge = (source, target)
            if source == target or edge in edges:
                continue
            if len(edges) >= MAX_EDGES:
                truncated = True
                break
            edges.add(edge)
        if truncated:
            break

    reverse: dict[str, set[str]] = {}
    for source, target in edges:
        reverse.setdefault(target, set()).add(source)
    return {
        "edges": [{"source": source, "target": target} for source, target in nsmallest(limit, edges)],
        "edge_count": len(edges),
        "unresolved_imports": unresolved,
        "truncated": truncated,
        "results_truncated": len(edges) > limit,
    }, reverse


def impact_report(
    reverse: dict[str, set[str]],
    changed_paths: list[str],
    indexed_paths: set[str],
    *,
    limit: int,
) -> dict:
    """Find reverse dependents by shortest distance from any changed path."""
    changed = set(changed_paths)
    distances = dict.fromkeys(changed, 0)
    pending = deque(changed)
    while pending:
        target = pending.popleft()
        for source in reverse.get(target, ()):
            if source not in distances:
                distances[source] = distances[target] + 1
                pending.append(source)

    dependent_count = len(distances) - len(changed)
    ranked = nsmallest(limit, ((distance, path) for path, distance in distances.items() if distance))
    return {
        "changed_paths": sorted(changed),
        "unindexed_paths": sorted(changed - indexed_paths),
        "dependents": [{"path": path, "distance": distance} for distance, path in ranked],
        "dependent_count": dependent_count,
        "results_truncated": dependent_count > limit,
    }
