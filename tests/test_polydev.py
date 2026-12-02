import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polydev.agent import TOOLS, _execute, instructions
from polydev.cli import main
from polydev.scanner import inspect
from polydev.workspace import Workspace, WorkspaceError


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "app.go").write_text("package main\n", encoding="utf-8")
        (self.root / "src" / "app.ts").write_text("const x: string = 'hello';\n", encoding="utf-8")
        (self.root / "src" / "app.py").write_text("def f(): return 1\n", encoding="utf-8")
        (self.root / ".env").write_text("PRIVATE=secret\n", encoding="utf-8")
        self.ws = Workspace(self.root)

    def test_scanner_detects_languages_without_secret_file(self):
        result = inspect(self.root)
        self.assertEqual(result["languages_by_file_count"]["Go"], 1)
        self.assertEqual(result["languages_by_file_count"]["TypeScript"], 1)
        self.assertEqual(result["languages_by_file_count"]["Python"], 1)
        self.assertEqual(result["primary_specialties"], ["Go", "TypeScript", "Python"])
        self.assertNotIn(".env", result["example_files"])

    def test_read_and_find(self):
        self.assertIn("const x", self.ws.read_file("src/app.ts")["content"])
        result = self.ws.search_text("package main")
        self.assertEqual(result["matches"][0]["path"], "src/app.go")
        self.assertNotIn("secret", str(self.ws.search_text("PRIVATE")))

    def test_no_parent_absolute_or_credentials(self):
        for name in ("../outside", "/etc/passwd", ".env", ".env.production", "a.pem", ".git/config"):
            with self.subTest(name=name), self.assertRaises(WorkspaceError):
                self.ws.resolve(name)

    def test_symlink_escape(self):
        outside = Path(self.temporary.name).parent / "__polydev_outside_never_read__"
        try:
            (self.root / "link").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable")
        with self.assertRaises(WorkspaceError):
            self.ws.resolve("link/file.txt")

    def test_git_diff_excludes_blocked_paths_and_stays_inside_workspace(self):
        for name in (".env", "src/.env.production", "src/.AWS/config", "src/id.pem"):
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("private fixture before\n", encoding="utf-8")
        outside = self.root / "outside.py"
        outside.write_text("outside before\n", encoding="utf-8")
        literal = self.root / "src" / "[draft].txt"
        literal.write_text("draft before\n", encoding="utf-8")
        self._stage_workspace_files()
        for name in (".env", "src/.env.production", "src/.AWS/config", "src/id.pem"):
            (self.root / name).write_text("private fixture after\n", encoding="utf-8")
        outside.write_text("outside after\n", encoding="utf-8")
        literal.write_text("draft after\n", encoding="utf-8")
        (self.root / "src" / "app.go").unlink()

        root_diff = self.ws.git_diff()
        self.assertEqual(root_diff["exit_code"], 0)
        self.assertIn("outside after", root_diff["stdout"])
        self.assertNotIn("private fixture", str(root_diff))
        self.assertNotIn(".env", str(root_diff))
        self.assertNotIn(".AWS", str(root_diff))
        self.assertNotIn("id.pem", str(root_diff))

        nested_diff = Workspace(self.root / "src").git_diff()
        self.assertEqual(nested_diff["exit_code"], 0)
        self.assertIn("draft after", nested_diff["stdout"])
        self.assertIn("-package main", nested_diff["stdout"])
        self.assertNotIn("outside", str(nested_diff))
        self.assertNotIn("private fixture", str(nested_diff))

    def test_git_diff_returns_empty_for_only_excluded_changes(self):
        self._stage_workspace_files()
        (self.root / ".env").write_text("PRIVATE=updated\n", encoding="utf-8")
        diff = self.ws.git_diff()
        self.assertEqual(diff["exit_code"], 0)
        self.assertEqual(diff["stdout"], "")

    def _stage_workspace_files(self):
        for argv in (["init"], ["add", "-f", "--", "."]):
            subprocess.run(["git", *argv], cwd=self.root, capture_output=True, check=True)

    def test_write_declined_by_default(self):
        with patch("builtins.input", return_value="n"):
            result = self.ws.write_file("src/app.py", "changed")
        self.assertFalse(result["written"])
        self.assertNotIn("changed", (self.root / "src" / "app.py").read_text())

    def test_write_approved(self):
        ws = Workspace(self.root, approve_writes=True)
        result = ws.write_file("src/new.py", "print('hello')\n")
        self.assertTrue(result["written"])
        self.assertEqual((self.root / "src" / "new.py").read_text(), "print('hello')\n")

    def test_write_interactive_yes(self):
        with patch("builtins.input", return_value="yes"):
            result = self.ws.write_file("src/new.txt", "works")
        self.assertTrue(result["written"])

    def test_checks_disabled_and_unknown_checks_denied(self):
        result = self.ws.run_check("go-test")
        self.assertFalse(result["executed"])
        with self.assertRaises(WorkspaceError):
            self.ws.run_check("rm -rf /")

    def test_tool_dispatch_rejects_unknown(self):
        result = _execute(self.ws, "run_shell", {"cmd": "echo hello"})
        self.assertIn("Unrecognized", result["error"])

    def test_cli_scan(self):
        self.assertEqual(main(["scan", str(self.root)]), 0)


class ProfileTests(unittest.TestCase):
    def test_expert_priority(self):
        content = instructions()
        self.assertIn("Go (Golang), TypeScript, and Python", content)
        self.assertIn("Never treat Python as secondary", content)

    def test_json_profile(self):
        here = Path(__file__).resolve().parents[1]
        profile = json.loads((here / "profiles" / "languages.json").read_text())
        self.assertEqual(profile["primary_expert_equal_priority"], ["Go", "TypeScript", "Python"])

    def test_tool_schemas_are_strict(self):
        names = [tool["name"] for tool in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for tool in TOOLS:
            self.assertTrue(tool["strict"])
            self.assertFalse(tool["parameters"]["additionalProperties"])
            self.assertEqual(set(tool["parameters"]["properties"]), set(tool["parameters"]["required"]))


if __name__ == "__main__":
    unittest.main()


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "file.py").write_text("print('hello')\n")

    def test_plan_mode_does_not_offer_tools(self):
        from polydev.agent import run_agent
        from types import SimpleNamespace
        class FakeResponses:
            def __init__(self):
                self.kwargs = []
            def create(self, **kwargs):
                self.kwargs.append(kwargs)
                return SimpleNamespace(output_text="Plan only", output=[], id="plan")
        client = SimpleNamespace(responses=FakeResponses())
        with patch("polydev.agent._client", return_value=client):
            answer = run_agent(self.root, "review architecture", "test-model", mode="plan")
        self.assertEqual(answer, "Plan only")
        self.assertNotIn("tools", client.responses.kwargs[0])

    def test_tool_loop_keeps_instructions_and_returns_final_text(self):
        from polydev.agent import run_agent
        from types import SimpleNamespace
        class FakeResponses:
            def __init__(self):
                self.kwargs = []
            def create(self, **kwargs):
                self.kwargs.append(kwargs)
                if len(self.kwargs) == 1:
                    call = SimpleNamespace(type="function_call", name="read_file", call_id="call-1", arguments='{"path":"file.py"}')
                    return SimpleNamespace(output_text="", output=[call], id="response-1")
                return SimpleNamespace(output_text="Read the file. No edits made.", output=[], id="response-2")
        client = SimpleNamespace(responses=FakeResponses())
        with patch("polydev.agent._client", return_value=client):
            answer = run_agent(self.root, "read file", "test-model", mode="run", max_steps=1)
        self.assertIn("No edits", answer)
        self.assertIn("Never treat Python as secondary", client.responses.kwargs[1]["instructions"])
        self.assertEqual(client.responses.kwargs[1]["previous_response_id"], "response-1")
        outcome = json.loads(client.responses.kwargs[1]["input"][0]["output"])
        self.assertIn("hello", outcome["content"])
