"""Exercise dependency edge limits and reverse change impact."""

import unittest
from unittest.mock import patch

from polydev.index_graph import build_graph, impact_report


class FakeResolver:
    def __init__(self, targets):
        self.targets = targets
        self.calls = []

    def resolve(self, language, importer, specifier):
        self.calls.append((language, importer, specifier))
        return self.targets.get(specifier, ())


class IndexGraphTests(unittest.TestCase):
    def test_edges_cover_all_targets_and_deduplicate_imports(self):
        resolver = FakeResolver({
            "local/tools": ("tools/a.go", "tools/b.go"),
            "./tools/a.go": ("tools/a.go",),
            "api": ("api.py",),
        })
        missing = ("Python", "api.py", "external")
        local = ("Go", "main.go", "local/tools")
        imports = [
            local, missing, ("Go", "main.go", "./tools/a.go"), local,
            ("Python", "worker.py", "api"), missing,
        ]

        report, reverse = build_graph(resolver, iter(imports), limit=5)

        self.assertEqual(report, {
            "edges": [
                {"source": "main.go", "target": "tools/a.go"},
                {"source": "main.go", "target": "tools/b.go"},
                {"source": "worker.py", "target": "api.py"},
            ],
            "edge_count": 3,
            "unresolved_imports": 1,
            "truncated": False,
            "results_truncated": False,
        })
        self.assertEqual(reverse, {
            "tools/a.go": {"main.go"}, "tools/b.go": {"main.go"}, "api.py": {"worker.py"},
        })
        self.assertEqual(resolver.calls, list(dict.fromkeys(imports)))

    def test_display_limit_preserves_edges_for_impact(self):
        resolver = FakeResolver({"target": ("target.py",)})
        imports = [("Python", path, "target") for path in ("z.py", "a.py")]

        report, reverse = build_graph(resolver, imports, limit=1)

        self.assertEqual(report["edges"], [{"source": "a.py", "target": "target.py"}])
        self.assertEqual(report["edge_count"], 2)
        self.assertTrue(report["results_truncated"])
        self.assertFalse(report["truncated"])
        self.assertEqual(reverse, {"target.py": {"a.py", "z.py"}})

    def test_excess_unique_edges_stop_computation(self):
        resolver = FakeResolver({"tools": ("tools/a.go", "tools/b.go", "tools/c.go")})
        imports = [("Go", "main.go", "tools")]
        with patch("polydev.index_graph.MAX_EDGES", 3):
            full, _ = build_graph(resolver, imports, limit=4)
        with patch("polydev.index_graph.MAX_EDGES", 2):
            capped, reverse = build_graph(resolver, imports, limit=4)

        self.assertFalse(full["truncated"])
        self.assertTrue(capped["truncated"])
        self.assertFalse(capped["results_truncated"])
        self.assertEqual(capped["edge_count"], 2)
        self.assertEqual(reverse, {"tools/a.go": {"main.go"}, "tools/b.go": {"main.go"}})

    def test_import_budget_counts_unresolved_and_repeated_input(self):
        resolver = FakeResolver({})
        missing = ("Python", "app.py", "external")
        imports = iter([missing, missing, ("Python", "app.py", "other")])

        with patch("polydev.index_graph.MAX_IMPORTS", 2):
            report, reverse = build_graph(resolver, imports, limit=2)

        self.assertTrue(report["truncated"])
        self.assertEqual(report["unresolved_imports"], 1)
        self.assertEqual(resolver.calls, [missing])
        self.assertEqual(reverse, {})

    def test_impact_uses_shortest_distance_and_excludes_changed_cycles(self):
        reverse = {
            "app.py": {"app.py", "a.py", "z.py"},
            "a.py": {"app.py", "middle.py"},
            "z.py": {"middle.py"},
            "other.py": {"first.py", "middle.py"},
            "middle.py": {"last.py"},
        }
        changed = ["other.py", "app.py", "app.py"]

        report = impact_report(reverse, changed, set(changed), limit=10)
        preview = impact_report(reverse, changed, set(changed), limit=2)

        self.assertEqual(report, {
            "changed_paths": ["app.py", "other.py"],
            "unindexed_paths": [],
            "dependents": [
                {"path": "a.py", "distance": 1},
                {"path": "first.py", "distance": 1},
                {"path": "middle.py", "distance": 1},
                {"path": "z.py", "distance": 1},
                {"path": "last.py", "distance": 2},
            ],
            "dependent_count": 5,
            "results_truncated": False,
        })
        self.assertEqual(preview["dependents"], report["dependents"][:2])
        self.assertEqual(preview["dependent_count"], 5)
        self.assertTrue(preview["results_truncated"])

    def test_impact_marks_unindexed_paths_and_follows_known_inbound_edges(self):
        reverse = {"unparsed.py": {"consumer.py"}}

        report = impact_report(
            reverse, ["unparsed.py", "missing.py"], {"consumer.py"}, limit=5,
        )

        self.assertEqual(report["unindexed_paths"], ["missing.py", "unparsed.py"])
        self.assertEqual(report["dependents"], [{"path": "consumer.py", "distance": 1}])
