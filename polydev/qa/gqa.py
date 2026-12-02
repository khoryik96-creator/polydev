"""Explicit, loopback-only adapter for the existing GQA HTTP API.

No Docker access and no access to GQA's database. GQA controls its own RBAC,
review execution, audit history, and test-runner constraints.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_MAX_BYTES = 1_000_000


class GQAError(RuntimeError):
    """Safe-to-display adapter error (never embed credentials or response body)."""


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        raise GQAError("GQA redirected a request; redirects are not followed")


def _loopback_url(base: str) -> str:
    parsed = urllib.parse.urlsplit(base)
    if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "[::1]", "::1"}
            or parsed.username or parsed.password or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment):
        raise GQAError("GQA_URL must be a plain loopback HTTP origin (e.g. http://127.0.0.1:8080)")
    try:
        if parsed.port is None or not (1 <= parsed.port <= 65535):
            raise GQAError("GQA_URL must include a valid local port")
    except ValueError as exc:
        raise GQAError("GQA_URL has an invalid port") from exc
    return base.rstrip("/")


def _uuid(value: str) -> str:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise GQAError("GQA project and review IDs must be UUIDs")
    return value


class GQAClient:
    def __init__(self, base_url: str | None = None, *, email: str | None = None,
                 password: str | None = None, origin: str | None = None, timeout: float = 8):
        self.base_url = _loopback_url(base_url or os.environ.get("GQA_URL", "http://127.0.0.1:8080"))
        self.email = email if email is not None else os.environ.get("GQA_EMAIL", "admin@gqa.local")
        self._password = password if password is not None else os.environ.get("GQA_PASSWORD", "")
        self.origin = origin or os.environ.get("GQA_ALLOWED_ORIGIN", "http://localhost:3000")
        if not 0.1 <= timeout <= 30:
            raise GQAError("Timeout must be between 0.1 and 30 seconds")
        self.timeout = timeout
        jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar), _RejectRedirect(),
            urllib.request.ProxyHandler({}),  # never use outbound proxy for local credentials
        )
        self._authenticated = False

    def _request(self, path: str, data: dict | None = None) -> Any:
        if not path.startswith("/api/") and path != "/healthz":
            raise GQAError("Unexpected GQA API path")
        if "?" in path or "#" in path or ".." in path or "//" in path:
            raise GQAError("Invalid GQA API path")
        body = json.dumps(data).encode("utf-8") if data is not None else None
        headers = {"Accept": "application/json"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": self.origin})
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers,
                                     method="POST" if data is not None else "GET")
        try:
            with self._opener.open(req, timeout=self.timeout) as response:
                payload = response.read(_MAX_BYTES + 1)
                if len(payload) > _MAX_BYTES:
                    raise GQAError("GQA response exceeded the safe size limit")
                return json.loads(payload)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise GQAError("GQA rejected authentication or the session expired") from None
            if exc.code == 403:
                raise GQAError("GQA denied the operation (check account role and allowed origin)") from None
            if exc.code == 404:
                raise GQAError("GQA resource was not found or project access was denied") from None
            raise GQAError(f"GQA request failed with HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise GQAError("Cannot reach the local GQA API. Check Docker and GQA_URL") from exc
        except (ValueError, UnicodeDecodeError) as exc:
            raise GQAError("GQA returned an invalid JSON response") from exc

    def health(self) -> dict:
        return self._request("/healthz")

    def login(self) -> None:
        if self._authenticated:
            return
        if not self._password:
            raise GQAError("Set GQA_PASSWORD in your local environment; do not pass it as a CLI argument")
        result = self._request("/api/auth/login", {"email": self.email, "password": self._password})
        if not isinstance(result, dict) or result.get("authenticated") is not True:
            raise GQAError("GQA did not confirm the account session")
        self._authenticated = True

    def _get(self, path: str) -> Any:
        self.login()
        return self._request(path)

    def projects(self) -> list[dict]:
        result = self._get("/api/projects")
        if not isinstance(result, list):
            raise GQAError("Unexpected projects response shape")
        return result

    def quality(self, project_id: str) -> dict:
        result = self._get(f"/api/projects/{_uuid(project_id)}/quality")
        if not isinstance(result, dict):
            raise GQAError("Unexpected quality response shape")
        return result

    def plans(self, project_id: str) -> list[dict]:
        result = self._get(f"/api/projects/{_uuid(project_id)}/plans")
        if not isinstance(result, list):
            raise GQAError("Unexpected QA plans response shape")
        return result

    def start_plan(self, project_id: str, *, prompt: str, environment: str = "local",
                   approve: bool = False) -> dict:
        """Request a QA plan; does NOT execute any tests or approve execution."""
        if not approve:
            raise GQAError("Creating a GQA plan requires explicit --approve")
        if not 10 <= len(prompt.strip()) <= 10000:
            raise GQAError("QA planning prompt must be 10..10000 characters")
        if environment not in {"local", "staging"}:
            raise GQAError("PolyDev supports only local/staging GQA plans; production is excluded")
        self.login()
        result = self._request(f"/api/projects/{_uuid(project_id)}/plans", {
            "prompt": prompt.strip(), "environment": environment})
        if not isinstance(result, dict):
            raise GQAError("Unexpected new QA plan response shape")
        return result

    def reviews(self, project_id: str) -> list[dict]:
        result = self._get(f"/api/projects/{_uuid(project_id)}/code-reviews")
        if not isinstance(result, list):
            raise GQAError("Unexpected code reviews response shape")
        return result

    def review(self, project_id: str, review_id: str) -> dict:
        result = self._get(f"/api/projects/{_uuid(project_id)}/code-reviews/{_uuid(review_id)}")
        if not isinstance(result, dict):
            raise GQAError("Unexpected code review response shape")
        return result

    def start_code_review(self, project_id: str, *, focus: str, approve: bool = False, commit_sha: str | None = None, required_paths: list[str] | None = None) -> dict:
        """Explicit state-changing operation; never called by the autonomous agent."""
        if not approve:
            raise GQAError("Starting a GQA review requires --approve")
        if len(focus) > 1000:
            raise GQAError("Review focus must be 1000 characters or fewer")
        data = {"focus": focus}
        if commit_sha is not None:
            if not isinstance(commit_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
                raise GQAError("Expected exact lowercase Git commit SHA")
            data["commit_sha"] = commit_sha
        if required_paths is not None:
            if commit_sha is None or not isinstance(required_paths,list) or not 1 <= len(required_paths) <= 80 or any(not isinstance(p,str) or not p or len(p)>1024 for p in required_paths) or len(set(required_paths))!=len(required_paths):
                raise GQAError("Required paths need an exact commit and 1..80 unique paths")
            data["required_paths"] = required_paths
            if len(json.dumps(data).encode()) > 60_000:
                raise GQAError("Candidate review payload exceeds safe size limit")
        self.login()
        result = self._request(f"/api/projects/{_uuid(project_id)}/code-reviews", data)
        if not isinstance(result, dict):
            raise GQAError("Unexpected new review response shape")
        return result
