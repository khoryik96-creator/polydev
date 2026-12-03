"""Exercise local, conservative import resolution across supported languages."""
import tempfile
import unittest
from pathlib import Path

from polydev.index_dependencies import DependencyResolver
from polydev.workspace import Workspace


class DependencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def resolver(self, *paths, modules=None):
        for path, contents in (modules or {}).items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(contents, encoding="utf-8")
        return DependencyResolver(Workspace(self.root), paths, tuple(modules or {}))

    def test_python_relative_absolute_and_src_layouts(self):
        resolve = self.resolver(
            "tools/start.py", "settings.py", "core/__init__.py", "core/models.py",
            "src/portal/__init__.py", "src/portal/transport.py", "src/portal/web/main.py",
            "src/portal/web/__init__.py", "src/portal/web/handlers.py",
            "packages/api/src/api/main.py", "packages/api/src/api/local.py", "src/task.py",
        ).resolve
        cases = [
            ("tools/start.py", "settings", ("settings.py",)),
            ("tools/start.py", "core", ("core/__init__.py",)),
            ("tools/start.py", "core.models", ("core/__init__.py", "core/models.py")),
            ("tools/start.py", "portal.transport", ("src/portal/__init__.py", "src/portal/transport.py")),
            ("src/portal/web/main.py", "..transport", ("src/portal/__init__.py", "src/portal/transport.py")),
            ("src/portal/web/main.py", "..*", ("src/portal/__init__.py",)),
            ("src/portal/web/main.py", "...task", ()),
            ("packages/api/src/api/main.py", ".local", ("packages/api/src/api/local.py",)),
            ("packages/api/src/api/main.py", "api.local", ("packages/api/src/api/local.py",)),
            ("src/task.py", ".portal", ()),
            ("core/models.py", "unknown", ()),
            ("core/models.py", ".unknown", ()),
            (
                "tools/start.py", "portal.web.handlers",
                ("src/portal/__init__.py", "src/portal/web/__init__.py", "src/portal/web/handlers.py"),
            ),
            (
                "src/portal/web/main.py", ".handlers",
                ("src/portal/__init__.py", "src/portal/web/__init__.py", "src/portal/web/handlers.py"),
            ),
        ]
        for importer, specifier, expected in cases:
            with self.subTest(importer=importer, specifier=specifier):
                self.assertEqual(resolve("Python", importer, specifier), expected)

    def test_python_rejects_ambiguity_and_shadowed_namespaces(self):
        resolve = self.resolver(
            "start.py", "common.py", "src/common.py",
            "namespace.py", "src/namespace/dependency.py",
            "pkg/__init__.py", "src/pkg/__init__.py", "src/pkg/dependency.py",
            "utility.py", "utility/__init__.py", "utility/item.py", "utility/item/__init__.py",
        ).resolve
        for specifier in ("common", "namespace.dependency", "pkg.dependency", "utility", "utility.item"):
            with self.subTest(specifier=specifier):
                self.assertEqual(resolve("Python", "start.py", specifier), ())

    def test_go_respects_module_boundaries_in_monorepos(self):
        resolve = self.resolver(
            "app/main.go", "app/lib/z.go", "app/lib/a.go", "app/lib/a_test.go",
            "app/lib/_scratch.go", "app/addon/run.go", "services/util/run.go", "legacy/run.go",
            modules={
                "app/go.mod": "module example.test/app // root app\ngo 1.24\n",
                "app/addon/go.mod": 'module "example.test/addon"\n',
                "services/go.mod": "module example.test/services\n",
                "legacy/go.mod": "module example.test/legacy\n",
            },
        ).resolve
        cases = [
            ("example.test/app", ("app/main.go",)),
            ("example.test/app/lib", ("app/lib/a.go", "app/lib/z.go")),
            ("example.test/app/addon", ()),
            ("example.test/addon", ("app/addon/run.go",)),
            ("example.test/services/util", ("services/util/run.go",)),
            ("example.test/legacy", ("legacy/run.go",)),
            ("example.test/app/../main", ()),
            ("example.test/application", ()),
            ("encoding/json", ()),
        ]
        for specifier, expected in cases:
            with self.subTest(specifier=specifier):
                self.assertEqual(resolve("Go", "app/main.go", specifier), expected)

    def test_go_rejects_duplicate_modules_and_invalid_module_boundaries(self):
        resolve = self.resolver(
            "main.go", "one/a.go", "two/b.go", "bad/c.go", "large/d.go",
            modules={
                "go.mod": "module example.test/top\n",
                "one/go.mod": "module example.test/duplicate\n",
                "two/go.mod": "module example.test/duplicate\n",
                "bad/go.mod": "module example.test/one\nmodule example.test/two\n",
                "large/go.mod": "module example.test/large\n//" + "x" * 35_000,
            },
        ).resolve
        for specifier in (
            "example.test/top/bad", "example.test/top/large", "example.test/duplicate",
            "example.test/one", "example.test/large",
        ):
            with self.subTest(specifier=specifier):
                self.assertEqual(resolve("Go", "main.go", specifier), ())

    def test_go_does_not_read_symlinked_manifest(self):
        with tempfile.TemporaryDirectory() as outside:
            manifest = Path(outside, "go.mod")
            manifest.write_text("module example.test/outside\n", encoding="utf-8")
            try:
                (self.root / "go.mod").symlink_to(manifest)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks unavailable")
            resolver = DependencyResolver(Workspace(self.root), ["main.go"], ["go.mod"])
            self.assertEqual(resolver.resolve("Go", "main.go", "example.test/outside"), ())

    def test_typescript_resolves_relative_files_and_directories(self):
        resolve = self.resolver(
            "web/main.ts", "web/service.ts", "web/widget.tsx", "web/schema.d.ts",
            "web/features/index.ts", "web/index.tsx", "shared/util.ts",
        ).resolve
        cases = [
            ("./service.ts", ("web/service.ts",)),
            ("./service.js", ("web/service.ts",)),
            ("./widget.jsx", ("web/widget.tsx",)),
            ("./schema.js", ("web/schema.d.ts",)),
            ("./features", ("web/features/index.ts",)),
            ("./features/", ("web/features/index.ts",)),
            (".", ("web/index.tsx",)),
            ("../shared/./util", ("shared/util.ts",)),
            ("./widget.mjs", ()),
            ("service", ()),
            ("@app/service", ()),
        ]
        for specifier, expected in cases:
            with self.subTest(specifier=specifier):
                self.assertEqual(resolve("TypeScript", "web/main.ts", specifier), expected)

    def test_typescript_rejects_ambiguous_or_outside_paths(self):
        resolve = self.resolver(
            "web/main.ts", "web/service.ts", "web/service.tsx", "web/features.ts",
            "web/features/index.ts", "outside.ts", "../escape.ts", "/escape.ts",
        ).resolve
        for specifier in (
            "./service", "./service.js", "./features", "../../escape", "/escape.ts",
            "./C:/escape.ts", "./service?raw", "./service#fragment", ".\\service.ts",
        ):
            with self.subTest(specifier=specifier):
                self.assertEqual(resolve("TypeScript", "web/main.ts", specifier), ())
        self.assertEqual(resolve("TypeScript", "web/main.ts", "../outside"), ("outside.ts",))
        self.assertEqual(resolve("TypeScript", "web/main.ts", "./features/"), ("web/features/index.ts",))
        self.assertEqual(resolve("TypeScript", "web/main.ts", "./service.tsx"), ("web/service.tsx",))
        self.assertEqual(resolve("TypeScript", "../escape.ts", "./outside"), ())
        self.assertEqual(resolve("TypeScript", "unindexed.ts", "./outside"), ())
        self.assertEqual(resolve("Python", "web/main.ts", "outside"), ())
