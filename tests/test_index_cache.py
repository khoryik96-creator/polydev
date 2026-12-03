import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polydev.index_cache import IndexCache


_FINGERPRINT = hashlib.sha256(b"current source").hexdigest()
_OTHER_FINGERPRINT = hashlib.sha256(b"changed source or parser").hexdigest()


def _entry(path="app.py", **overrides):
    return {
        "language": "Python", "path": path, "kind": "function",
        "name": "startup", "line": 1, "end_line": 2, **overrides,
    }


class IndexCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.root.mkdir()
        self.cache_path = self.root / ".polydev" / "index.json"

    def test_reads_are_local_and_save_prunes_unreferenced_records(self):
        first = IndexCache(self.root)
        entries = [_entry()]
        first.put("app.py", _FINGERPRINT, entries)
        first.put("unused.py", _FINGERPRINT, [_entry("unused.py")])
        self.assertFalse(self.cache_path.parent.exists())
        entries[0]["name"] = "changed by caller"
        self.assertTrue(first.save())

        scan = IndexCache(self.root)
        self.assertIsNone(scan.get("unused.py", _OTHER_FINGERPRINT))
        reused = scan.get("app.py", _FINGERPRINT)
        self.assertEqual(reused, [_entry()])
        reused[0]["name"] = "changed by reader"
        self.assertEqual(scan.get("app.py", _FINGERPRINT), [_entry()])
        scan.put("helpers.py", _FINGERPRINT, [])
        self.assertTrue(scan.save())

        saved = IndexCache(self.root)
        self.assertIsNone(saved.get("unused.py", _FINGERPRINT))
        self.assertEqual(saved.get("app.py", _FINGERPRINT), [_entry()])
        self.assertEqual(saved.get("helpers.py", _FINGERPRINT), [])
        self.assertIsNone(saved.get("helpers.py", _OTHER_FINGERPRINT))

    def test_corrupt_or_invalid_records_are_cache_misses(self):
        self.cache_path.parent.mkdir()
        self.cache_path.write_bytes(b"invalid JSON")
        self.assertIsNone(IndexCache(self.root).get("app.py", _FINGERPRINT))
        for overrides in (
            {"source": "not index metadata"}, {"language": "Go"}, {"path": "../other.py"},
            {"kind": ["invalid"]}, {"name": "bad\nname"}, {"line": True}, {"end_line": 0},
        ):
            with self.subTest(overrides=overrides):
                self.cache_path.write_text(json.dumps({
                    "version": 1,
                    "files": {"app.py": {"fingerprint": _FINGERPRINT, "entries": [_entry(**overrides)]}},
                }), encoding="utf-8")
                self.assertIsNone(IndexCache(self.root).get("app.py", _FINGERPRINT))

        rebuilt = IndexCache(self.root)
        rebuilt.put("app.py", _FINGERPRINT, [_entry()])
        self.assertTrue(rebuilt.save())
        self.assertEqual(IndexCache(self.root).get("app.py", _FINGERPRINT), [_entry()])

    def test_unsafe_paths_are_not_retained(self):
        cache = IndexCache(self.root)
        for path in ("../outside.py", "/outside.py", ".aws/config.py", "nested/.env.secret.py",
                     "a//b.py", "C:/outside.py", "a\\b.py"):
            with self.subTest(path=path):
                cache.put(path, _FINGERPRINT, [_entry(path)])
                self.assertIsNone(cache.get(path, _FINGERPRINT))

    def test_read_and_write_budgets_keep_cache_bounded(self):
        with patch("polydev.index_cache.MAX_CACHE_BYTES", 300):
            cache = IndexCache(self.root)
            cache.put("app.py", _FINGERPRINT, [_entry()])
            cache.put("other.py", _FINGERPRINT, [_entry("other.py")])
            self.assertTrue(cache.save())
            self.assertLessEqual(self.cache_path.stat().st_size, 300)
            restored = IndexCache(self.root)
            self.assertEqual(restored.get("app.py", _FINGERPRINT), [_entry()])
            self.assertIsNone(restored.get("other.py", _FINGERPRINT))
        with patch("polydev.index_cache.MAX_CACHE_BYTES", 50):
            self.assertIsNone(IndexCache(self.root).get("app.py", _FINGERPRINT))

    def test_existing_nonregular_cache_is_left_alone(self):
        self.cache_path.mkdir(parents=True)
        cache = IndexCache(self.root)
        self.assertIsNone(cache.get("app.py", _FINGERPRINT))
        self.assertFalse(cache.save())
        self.assertTrue(self.cache_path.is_dir())

    def test_state_directory_symlink_is_ignored(self):
        external = self._external_cache()
        self._symlink(self.cache_path.parent, external.parent, directory=True)
        self._assert_unavailable_cache(external)

    def test_cache_file_symlink_is_ignored(self):
        external = self._external_cache()
        self.cache_path.parent.mkdir()
        self._symlink(self.cache_path, external)
        self._assert_unavailable_cache(external)

    def test_failed_replace_preserves_previous_cache_and_other_state(self):
        first = IndexCache(self.root)
        first.put("app.py", _FINGERPRINT, [_entry()])
        self.assertTrue(first.save())
        notes = self.cache_path.with_name("memory.json")
        notes.write_bytes(b"existing project notes")
        previous = self.cache_path.read_bytes()

        next_scan = IndexCache(self.root)
        next_scan.put("changed.py", _OTHER_FINGERPRINT, [_entry("changed.py")])
        with patch("polydev.index_cache.os.replace", side_effect=PermissionError):
            self.assertFalse(next_scan.save())
        self.assertEqual(self.cache_path.read_bytes(), previous)
        self.assertEqual(notes.read_bytes(), b"existing project notes")
        self.assertEqual(set(self.cache_path.parent.iterdir()), {self.cache_path, notes})

    def _external_cache(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        cache = IndexCache(outside)
        cache.put("app.py", _FINGERPRINT, [_entry()])
        self.assertTrue(cache.save())
        return outside / ".polydev" / "index.json"

    def _symlink(self, link, target, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable")

    def _assert_unavailable_cache(self, external):
        previous = external.read_bytes()
        cache = IndexCache(self.root)
        self.assertIsNone(cache.get("app.py", _FINGERPRINT))
        cache.put("new.py", _FINGERPRINT, [_entry("new.py")])
        self.assertFalse(cache.save())
        self.assertEqual(external.read_bytes(), previous)
