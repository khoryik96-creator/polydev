"""Exercise local syntax indexing through its Python and CLI entrypoints."""

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from polydev.cli import main
from polydev.index import build_index


HAS_GRAMMARS = all(
    importlib.util.find_spec(package) is not None
    for package in ("tree_sitter", "tree_sitter_go", "tree_sitter_typescript")
)


class IndexTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_python_symbols_imports_and_line_ranges(self):
        self.write(
            "app/web.py",
            "from . import transport\n"
            "from .lib import Response\n"
            "import os, sys\n"
            "class Server:\n"
            "    async def serve(self):\n"
            "        def inner():\n"
            "            return transport\n"
            "        return inner()\n",
        )
        report = build_index(self.root)
        entries = {entry["name"]: entry for entry in report["entries"]}
        self.assertEqual(set(entries), {
            ".lib", ".transport", "os", "sys", "Server", "Server.serve", "Server.serve.inner",
        })
        self.assertEqual(entries["Server.serve"], {
            "name": "Server.serve", "kind": "method", "path": "app/web.py", "language": "Python",
            "line": 5, "end_line": 8,
        })
        self.assertEqual(entries["Server.serve.inner"]["kind"], "function")
        self.assertEqual(entries[".transport"]["kind"], "import")
        self.assertEqual(report["indexed_files"], 1)
        self.assertFalse(report["scan_truncated"])

    def test_query_prefers_exact_names_over_prefixes_and_paths(self):
        self.write("a.py", "def serve_forever(): pass\n")
        self.write("m.py", "class Server:\n    def serve(self): pass\n")
        self.write("z.py", "def serve(): pass\n")
        self.write("serve/z.py", "def bootstrap(): pass\n")
        report = build_index(self.root, query=" SerVE ", limit=3)
        self.assertEqual(
            [entry["name"] for entry in report["entries"]],
            ["serve", "Server.serve", "serve_forever"],
        )
        self.assertTrue(report["results_truncated"])
        self.assertGreater(report["matches"], len(report["entries"]))

    def test_query_and_limit_validation(self):
        with self.assertRaisesRegex(ValueError, "query"):
            build_index(self.root, query=" ")
        with self.assertRaisesRegex(ValueError, "limit"):
            build_index(self.root, limit=501)

    def test_skips_sensitive_paths_and_malformed_or_oversized_source(self):
        self.write("app.py", "raise RuntimeError('Indexing must not execute the source')\ndef startup(): pass\n")
        self.write("bad.py", "invalid def")
        self.write("large.py", "#" * 128_001)
        self.write(".aws/secret.py", "def stash(): pass\n")
        self.write(".polydev/notes.py", "def diary(): pass\n")
        self.write(".env.production.py", "def token(): pass\n")
        report = build_index(self.root)
        self.assertEqual([entry["name"] for entry in report["entries"]], ["startup"])
        self.assertEqual(report["parse_errors"], 1)
        self.assertEqual(report["oversized_files"], 1)

    def test_does_not_follow_source_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory, "outside.py")
            target.write_text("def outside(): pass\n", encoding="utf-8")
            try:
                (self.root / "link.py").symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks unavailable")
            report = build_index(self.root)
            self.assertEqual(report["entries"], [])
            self.assertEqual(report["examined_files"], 0)

    def test_scan_budgets(self):
        self.write("a.py", "def first(): pass\n")
        self.write("b.py", "def second(): pass\n")
        with patch("polydev.index.MAX_FILES", 1):
            report = build_index(self.root)
        self.assertTrue(report["scan_truncated"])
        self.assertEqual(report["indexed_files"], 1)
        with patch("polydev.index.MAX_BYTES", 20):
            report = build_index(self.root)
        self.assertTrue(report["scan_truncated"])
        self.assertEqual(report["indexed_files"], 1)

    def test_missing_optional_parsers_are_reported(self):
        self.write("app.go", "package app\nfunc Startup() {}\n")
        self.write("view.tsx", "export const View = () => <div />")
        self.write("app.py", "def startup(): pass\n")
        with patch("polydev.index._new_parser", return_value=None):
            report = build_index(self.root)
        self.assertEqual(report["unavailable_languages"], ["Go", "TypeScript"])
        self.assertEqual(report["indexed_files"], 1)
        self.assertEqual(report["parse_errors"], 0)

    @unittest.skipUnless(HAS_GRAMMARS, "Requires the index extra")
    def test_go_typescript_and_tsx_grammars(self):
        self.write(
            "go/main.go",
            "package main\nimport (\n  \"net/http\"\n  `fmt`\n)\n"
            "type Server[T any] struct {}\n"
            "type Handler interface { Serve() }\n"
            "func (s *Server[T]) Serve() {}\n"
            "func main() {}\n",
        )
        self.write(
            "web/main.ts",
            "import type { Options } from './options';\n"
            "export { start } from './entry';\n"
            "export interface Services { start(): void }\n"
            "export class Server { private run = () => {}; }\n"
            "export const start = () => new Server();\n",
        )
        self.write("web/view.tsx", "export function View() { return <div />; }\n")
        report = build_index(self.root)
        entries = {(entry["language"], entry["name"]): entry for entry in report["entries"]}
        self.assertEqual(report["indexed_files"], 3)
        self.assertEqual(report["unavailable_languages"], [])
        for language, name, kind in [
            ("Go", "main", "function"), ("Go", "Server", "type"),
            ("Go", "Server.Serve", "method"), ("Go", "Handler.Serve", "method"),
            ("Go", "net/http", "import"), ("Go", "fmt", "import"),
            ("TypeScript", "./options", "import"), ("TypeScript", "./entry", "import"),
            ("TypeScript", "Services", "interface"), ("TypeScript", "Services.start", "method"),
            ("TypeScript", "Server.run", "method"), ("TypeScript", "start", "function"),
            ("TypeScript", "View", "function"),
        ]:
            with self.subTest(language=language, name=name):
                self.assertEqual(entries[(language, name)]["kind"], kind)
        self.assertEqual(entries[("Go", "Server.Serve")]["line"], 8)
        self.assertEqual(entries[("TypeScript", "View")]["path"], "web/view.tsx")

    @unittest.skipUnless(HAS_GRAMMARS, "Requires the index extra")
    def test_typescript_import_assignment_and_dotted_namespace(self):
        self.write(
            "legacy.ts",
            'import client = require("./client");\n'
            'namespace services /* shared */ . api.v2 { export function start() {} }\n',
        )
        report = build_index(self.root)
        self.assertEqual(
            [(entry["kind"], entry["name"]) for entry in report["entries"]],
            [("import", "./client"), ("namespace", "services.api.v2"),
             ("function", "services.api.v2.start")],
        )

    def test_index_cli_json(self):
        self.write("service.py", "def serve(): pass\n")
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(["index", str(self.root), "--query", "serve", "--limit", "1"])
        self.assertEqual(result, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["entries"][0]["name"], "serve")
