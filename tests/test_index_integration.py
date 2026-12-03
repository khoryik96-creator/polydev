"""Exercise dependency indexing and caching through the public entry points."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from polydev.index import build_index


HAS_GO = all(
    importlib.util.find_spec(package) is not None
    for package in ("tree_sitter", "tree_sitter_go")
)
HAS_TYPESCRIPT = all(
    importlib.util.find_spec(package) is not None
    for package in ("tree_sitter", "tree_sitter_typescript")
)


class IndexIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def rewrite_same_size(self, path, old, new):
        original = path.read_text(encoding="utf-8")
        self.assertIn(old, original)
        metadata = path.stat()
        path.write_text(original.replace(old, new), encoding="utf-8")
        os.utime(path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        self.assertEqual(path.stat().st_size, metadata.st_size)

    def write_go_module(self):
        manifest = self.write("worker/go.mod", "module example.com/acme/first\n\ngo 1.24\n")
        self.write(
            "worker/cmd/worker/main.go",
            'package main\nimport "example.com/acme/first/store"\n'
            "func main() { store.Read() }\n",
        )
        self.write("worker/store/data.go", "package store\nfunc Read() {}\n")
        return manifest

    def test_default_and_dependency_impact_reads_do_not_write(self):
        self.write("api/store.py", "def read(): return 42\n")
        self.write("api/service.py", "from .store import read\n")
        self.write("api/server.py", "from api.service import read\n")
        self.write("api/jobs.py", "from api.service import read\n")
        before = {
            path.relative_to(self.root): path.read_bytes() if path.is_file() else None
            for path in self.root.rglob("*")
        }

        plain = build_index(self.root)
        self.assertNotIn("cache", plain)
        self.assertNotIn("dependencies", plain)
        report = build_index(self.root, impact_paths=["api/store.py"])

        self.assertEqual(report["dependencies"]["edges"], [
            {"source": "api/jobs.py", "target": "api/service.py"},
            {"source": "api/server.py", "target": "api/service.py"},
            {"source": "api/service.py", "target": "api/store.py"},
        ])
        self.assertEqual(report["impact"]["dependents"], [
            {"path": "api/service.py", "distance": 1},
            {"path": "api/jobs.py", "distance": 2},
            {"path": "api/server.py", "distance": 2},
        ])
        self.assertEqual(report["impact"]["dependent_count"], 3)
        self.assertEqual(report["impact"]["unindexed_paths"], [])
        after = {
            path.relative_to(self.root): path.read_bytes() if path.is_file() else None
            for path in self.root.rglob("*")
        }
        self.assertEqual(after, before)

    def test_same_size_edit_invalidates_only_changed_source(self):
        importer = self.write("app/use.py", "from .alpha import read\n")
        self.write("app/alpha.py", "def read(): return 1\n")
        self.write("app/bravo.py", "def read(): return 2\n")

        initial = build_index(self.root, dependencies=True, use_cache=True)
        self.assertEqual(initial["dependencies"]["edges"], [
            {"source": "app/use.py", "target": "app/alpha.py"},
        ])
        self.assertEqual(initial["cache"]["misses"], 3)
        self.assertTrue(initial["cache"]["saved"])

        self.rewrite_same_size(importer, "alpha", "bravo")
        refreshed = build_index(self.root, dependencies=True, use_cache=True)
        self.assertEqual(refreshed["dependencies"]["edges"], [
            {"source": "app/use.py", "target": "app/bravo.py"},
        ])
        self.assertEqual(refreshed["cache"]["hits"], 2)
        self.assertEqual(refreshed["cache"]["misses"], 1)

    def test_python_from_import_retains_submodule_and_package_edges_when_cached(self):
        self.write("pkg/__init__.py", "VALUE = 1\n")
        self.write("pkg/sibling.py", "def start(): pass\n")
        self.write("consumer.py", "from pkg import sibling as worker, VALUE\n")

        first = build_index(self.root, dependencies=True, use_cache=True)
        cached = build_index(self.root, use_cache=True, impact_paths=["pkg/sibling.py"])

        self.assertEqual(cached["cache"]["hits"], 3)
        self.assertEqual(cached["dependencies"]["edges"], first["dependencies"]["edges"])
        self.assertEqual(cached["dependencies"]["edges"], [
            {"source": "consumer.py", "target": "pkg/__init__.py"},
            {"source": "consumer.py", "target": "pkg/sibling.py"},
        ])
        self.assertEqual(cached["dependencies"]["unresolved_imports"], 0)
        self.assertEqual(cached["impact"]["dependents"], [{"path": "consumer.py", "distance": 1}])
        self.assertEqual(
            [entry["name"] for entry in cached["entries"] if entry["path"] == "consumer.py"], ["pkg"],
        )

    def test_parse_error_in_target_preserves_known_inbound_edges(self):
        self.write("pkg/bad.py", "invalid def\n")
        self.write("consumer.py", "import pkg.bad\n")

        report = build_index(self.root, impact_paths=["pkg/bad.py"])

        self.assertEqual(report["parse_errors"], 1)
        self.assertEqual(report["impact"]["unindexed_paths"], ["pkg/bad.py"])
        self.assertTrue(report["impact"]["coverage_limited"])
        self.assertEqual(report["impact"]["dependents"], [{"path": "consumer.py", "distance": 1}])

    def test_relative_from_import_tracks_the_package_without_self_edges(self):
        self.write("pkg/__init__.py", "LIMIT = 5\nfrom . import config\n")
        self.write("pkg/config.py", "from . import LIMIT\n")

        report = build_index(self.root, impact_paths=["pkg/__init__.py"])

        self.assertEqual(report["dependencies"]["edges"], [
            {"source": "pkg/__init__.py", "target": "pkg/config.py"},
            {"source": "pkg/config.py", "target": "pkg/__init__.py"},
        ])
        self.assertEqual(report["impact"]["dependents"], [{"path": "pkg/config.py", "distance": 1}])

    @unittest.skipUnless(HAS_GO, "Requires the Go index grammar")
    def test_manifest_edit_reresolves_cached_go_sources(self):
        manifest = self.write_go_module()
        initial = build_index(self.root, dependencies=True, use_cache=True)
        self.assertEqual(initial["dependencies"]["edges"], [
            {"source": "worker/cmd/worker/main.go", "target": "worker/store/data.go"},
        ])
        self.assertTrue(initial["cache"]["saved"])

        self.rewrite_same_size(manifest, "first", "other")
        refreshed = build_index(self.root, dependencies=True, use_cache=True)
        self.assertEqual(refreshed["dependencies"]["edges"], [])
        self.assertEqual(refreshed["cache"]["hits"], 2)
        self.assertEqual(refreshed["cache"]["misses"], 0)

    def test_cli_combines_dependencies_impact_and_cache_in_mixed_workspace(self):
        self.write("api/store.py", "def read(): return 42\n")
        self.write("api/main.py", "from .store import read\n")
        self.write_go_module()
        self.write("web/src/data.ts", "export const read = () => 42;\n")
        self.write("web/src/app.ts", 'import { read } from "./data.js";\nexport const app = read;\n')
        command = [
            sys.executable, "-m", "polydev", "index", str(self.root),
            "--dependencies", "--impact", "api/store.py", "--cache",
        ]

        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        expected_edges = [{"source": "api/main.py", "target": "api/store.py"}]
        for language, available, source, target in [
            ("Go", HAS_GO, "worker/cmd/worker/main.go", "worker/store/data.go"),
            ("TypeScript", HAS_TYPESCRIPT, "web/src/app.ts", "web/src/data.ts"),
        ]:
            with self.subTest(language=language):
                if available:
                    expected_edges.append({"source": source, "target": target})
                else:
                    self.assertIn(language, report["unavailable_languages"])
        self.assertCountEqual(report["dependencies"]["edges"], expected_edges)
        self.assertEqual(report["impact"]["changed_paths"], ["api/store.py"])
        self.assertEqual(report["impact"]["dependents"], [{"path": "api/main.py", "distance": 1}])
        self.assertTrue(report["cache"]["saved"])
