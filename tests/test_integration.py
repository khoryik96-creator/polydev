"""Exercises v0.2 local state and the GQA HTTP contract against fake local API."""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from polydev.cli import main
from polydev.memory import MemoryError, ProjectMemory
from polydev.qa.gates import assess_quality
from polydev.qa.gqa import GQAClient, GQAError
from polydev.verify import verify
from polydev.workspace import Workspace, WorkspaceError

PROJECT = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
REVIEW = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
QUALITY = {"sample_runs": 4, "scenarios": 2, "failing": 0,
           "regressions": 0, "infrastructure_failures": 0, "truncated": False}
REVIEWS = [{"id": REVIEW, "status": "completed", "severity_counts": {"critical": 0, "high": 0}}]


class FakeGQA(BaseHTTPRequestHandler):
    requests = []
    def log_message(self, fmt, *args):
        pass

    def respond(self, code, payload, headers=None):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.__class__.requests.append(("GET", self.path))
        if self.path == "/healthz":
            return self.respond(200, {"status": "ok"})
        if self.headers.get("Cookie") != "gqa_session=123":
            return self.respond(401, {"error": "unauthorized"})
        if self.path == "/api/projects":
            return self.respond(200, [{"id": PROJECT, "name": "Demo"}])
        if self.path == f"/api/projects/{PROJECT}/plans":
            return self.respond(200, [{"id": REVIEW, "status": "draft"}])
        if self.path == f"/api/projects/{PROJECT}/quality":
            return self.respond(200, QUALITY)
        if self.path == f"/api/projects/{PROJECT}/code-reviews":
            return self.respond(200, REVIEWS)
        if self.path == f"/api/projects/{PROJECT}/code-reviews/{REVIEW}":
            return self.respond(200, REVIEWS[0])
        return self.respond(404, {"error": "not found"})

    def do_POST(self):
        self.__class__.requests.append(("POST", self.path))
        if self.headers.get("Origin") != "http://localhost:3000":
            return self.respond(403, {"error": "bad origin"})
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/auth/login":
            if data != {"email": "admin@gqa.local", "password": "test-password"}:
                return self.respond(401, {"error": "bad password"})
            return self.respond(200, {"authenticated": True}, {"Set-Cookie": "gqa_session=123; Path=/api; HttpOnly"})
        if self.path == f"/api/projects/{PROJECT}/plans":
            if self.headers.get("Cookie") != "gqa_session=123":
                return self.respond(401, {"error": "unauthenticated"})
            return self.respond(201, {"id": REVIEW, "status": "draft", "prompt": data["prompt"]})
        if self.path == f"/api/projects/{PROJECT}/code-reviews":
            if self.headers.get("Cookie") != "gqa_session=123":
                return self.respond(401, {"error": "unauthenticated"})
            return self.respond(200, {"id": REVIEW, "status": "running", "focus": data["focus"]})
        return self.respond(404, {"error": "unknown"})


class GQAIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGQA)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        FakeGQA.requests.clear()
        self.client = GQAClient(self.url, password="test-password")

    def test_reject_non_loopback_and_url_tricks(self):
        for url in ["https://127.0.0.1:8080", "http://example.com:8080", "http://localhost:8080@evil.test:99",
                    "http://127.0.0.1:80/path", "http://127.0.0.1:8080#hash", "http://localhost:bad"]:
            with self.subTest(url=url), self.assertRaises(GQAError):
                GQAClient(url)

    def test_health_no_login(self):
        self.assertEqual(self.client.health()["status"], "ok")
        self.assertEqual(FakeGQA.requests, [("GET", "/healthz")])

    def test_cookie_auth_and_read_api(self):
        self.assertEqual(self.client.projects()[0]["name"], "Demo")
        self.assertEqual(self.client.quality(PROJECT)["scenarios"], 2)
        self.assertEqual(self.client.plans(PROJECT)[0]["status"], "draft")
        self.assertEqual(self.client.reviews(PROJECT)[0]["id"], REVIEW)
        self.assertEqual(self.client.review(PROJECT, REVIEW)["status"], "completed")
        self.assertEqual(sum(name == "POST" for name, path in FakeGQA.requests), 1)

    def test_plan_generation_requires_explicit_approval(self):
        with self.assertRaises(GQAError):
            self.client.start_plan(PROJECT, prompt="Test the homepage")
        self.assertEqual(FakeGQA.requests, [])
        created = self.client.start_plan(PROJECT, prompt="Test the homepage", approve=True)
        self.assertEqual(created["status"], "draft")
        with self.assertRaises(GQAError):
            self.client.start_plan(PROJECT, prompt="Test the homepage", environment="production", approve=True)

    def test_mutation_requires_explicit_approval(self):
        with self.assertRaises(GQAError):
            self.client.start_code_review(PROJECT, focus="security")
        self.assertEqual(FakeGQA.requests, [])
        r = self.client.start_code_review(PROJECT, focus="security", approve=True)
        self.assertEqual(r["status"], "running")
        self.assertEqual(sum(path.endswith("/code-reviews") and name == "POST"
                             for name, path in FakeGQA.requests), 1)

    def test_invalid_id_never_sends_endpoint_request(self):
        with self.assertRaises(GQAError):
            self.client.quality("../../users")
        self.assertEqual(FakeGQA.requests, [])

    def test_missing_password_and_wrong_password(self):
        with self.assertRaisesRegex(GQAError, "GQA_PASSWORD"):
            GQAClient(self.url, password="").projects()
        with self.assertRaisesRegex(GQAError, "rejected authentication"):
            GQAClient(self.url, password="WRONG").projects()

    def test_cli_integration(self):
        with patch.dict(os.environ, {"GQA_URL": self.url, "GQA_PASSWORD": "test-password"}):
            self.assertEqual(main(["qa", "projects"]), 0)
            self.assertEqual(main(["qa", "quality", PROJECT]), 0)

    def test_verify_with_history_never_release_approved(self):
        with tempfile.TemporaryDirectory() as root:
            result = verify(Path(root), gqa_project=PROJECT, client=self.client)
            self.assertEqual(result["verdict"], "historical_evidence_only")
            self.assertFalse(result["release_approved"])


class GateTests(unittest.TestCase):
    def test_no_evidence_is_never_clean(self):
        result = assess_quality({**QUALITY, "sample_runs": 0, "scenarios": 0}, REVIEWS)
        self.assertEqual(result["verdict"], "insufficient_evidence")

    def test_regression_blocker(self):
        result = assess_quality({**QUALITY, "regressions": 1}, REVIEWS)
        self.assertEqual(result["verdict"], "blocked")

    def test_infrastructure_blocker(self):
        result = assess_quality({**QUALITY, "infrastructure_failures": 1}, REVIEWS)
        self.assertEqual(result["verdict"], "blocked")

    def test_suspected_critical_requires_review(self):
        result = assess_quality(QUALITY, [{**REVIEWS[0], "severity_counts": {"critical": 1}}])
        self.assertEqual(result["verdict"], "review_required")

    def test_missing_review_requires_review(self):
        self.assertEqual(assess_quality(QUALITY, [])["verdict"], "review_required")

    def test_historical_pass_not_approval(self):
        result = assess_quality(QUALITY, REVIEWS)
        self.assertEqual(result["verdict"], "historical_checks_passed")
        self.assertFalse(result["release_approved"])

    def test_malformed_missing_fields(self):
        self.assertEqual(assess_quality({"sample_runs": 1})["verdict"], "insufficient_evidence")


class LocalStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_memory_add_list_remove_and_secrets(self):
        memory = ProjectMemory(self.root)
        self.assertEqual(memory.list(), [])
        new = memory.add("Go, TypeScript and Python are equal priorities")
        self.assertIn("Python", memory.prompt_excerpt())
        self.assertEqual(memory.list()[0]["id"], new["id"])
        with self.assertRaises(MemoryError):
            memory.add("api_key=sk-this-is-a-key")
        self.assertTrue(memory.remove(new["id"]))
        self.assertEqual(memory.list(), [])

    def test_write_rollback_existing_file(self):
        existing = self.root / "app.py"
        existing.write_text("print(1)\n")
        ws = Workspace(self.root, approve_writes=True)
        ws.write_file("app.py", "print(2)\n")
        self.assertEqual(len(ws.write_history()["events"]), 1)
        with self.assertRaisesRegex(WorkspaceError, "approve-rollback"):
            ws.rollback_last()
        restored = ws.rollback_last(approve=True)
        self.assertTrue(restored["previously_existed"])
        self.assertEqual(existing.read_text(), "print(1)\n")

    def test_write_rollback_new_file(self):
        ws = Workspace(self.root, approve_writes=True)
        ws.write_file("new.ts", "const x = 1;")
        ws.rollback_last(approve=True)
        self.assertFalse((self.root / "new.ts").exists())

    def test_rollback_refuses_external_edits(self):
        ws = Workspace(self.root, approve_writes=True)
        ws.write_file("new.go", "package main\n")
        (self.root / "new.go").write_text("changed after agent\n")
        with self.assertRaisesRegex(WorkspaceError, "changed since"):
            ws.rollback_last(approve=True)
        self.assertEqual((self.root / "new.go").read_text(), "changed after agent\n")

    def test_rollback_after_two_writes(self):
        existing = self.root / "a.py"
        existing.write_text("old\n")
        ws = Workspace(self.root, approve_writes=True)
        ws.write_file("a.py", "middle\n")
        ws.write_file("a.py", "new\n")
        ws.rollback_last(approve=True)
        self.assertEqual(existing.read_text(), "middle\n")
        ws.rollback_last(approve=True)
        self.assertEqual(existing.read_text(), "old\n")

    def test_verify_requires_exec_approval(self):
        with self.assertRaisesRegex(ValueError, "--allow-exec"):
            verify(self.root, checks=["python-unittest"])

    def test_bad_checks_rejected_without_execution(self):
        with self.assertRaisesRegex(ValueError, "Unknown check"):
            verify(self.root, checks=["rm -rf /"], allow_exec=True)

    def test_memory_symlink_guard(self):
        try:
            (self.root / ".polydev").symlink_to(self.root / "external", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable")
        with self.assertRaises(MemoryError):
            ProjectMemory(self.root).add("note")


if __name__ == "__main__":
    unittest.main()
