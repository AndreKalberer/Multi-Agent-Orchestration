"""Tests for the Phase 4e dashboard auth.

Behavior under test:
  - When no token is configured, every request is allowed (preserves
    the historic localhost-only no-auth UX).
  - When a token is configured, requests need either the Authorization
    header or ?token=… query param. Missing/wrong token → 401.
"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


class _AuthHttpFixture(unittest.TestCase):
    """Spin up a real dashboard server on an ephemeral port for each
    test. Each test resets the module-level auth token so other tests
    aren't affected."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "orchestrator.db"
        self._patches = [
            patch("store.DB_PATH", self.db_path),
            patch("dashboard.store.DB_PATH", self.db_path),
        ]
        for p in self._patches:
            p.start()
        import store
        store.init_db()
        from dashboard.server import Handler, _set_required_token
        # Reset to "no token required" each test; subclasses opt in.
        _set_required_token(None)
        self.set_required_token = _set_required_token
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.set_required_token(None)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5.0)
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"


class TestDashboardAuthDisabled(_AuthHttpFixture):
    def test_request_succeeds_when_no_token_required(self):
        with urllib.request.urlopen(
                self._url("/api/projects"), timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read())
            self.assertIn("projects", data)


class TestDashboardAuthEnabled(_AuthHttpFixture):
    TOKEN = "test-secret-token-abc123"

    def setUp(self):
        super().setUp()
        self.set_required_token(self.TOKEN)

    def test_missing_token_yields_401(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(
                self._url("/api/projects"), timeout=5.0)
        self.assertEqual(ctx.exception.code, 401)

    def test_wrong_token_yields_401(self):
        req = urllib.request.Request(
            self._url("/api/projects"),
            headers={"Authorization": "Bearer not-the-token"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5.0)
        self.assertEqual(ctx.exception.code, 401)

    def test_correct_bearer_header_passes(self):
        req = urllib.request.Request(
            self._url("/api/projects"),
            headers={"Authorization": f"Bearer {self.TOKEN}"},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("projects", json.loads(resp.read()))

    def test_correct_query_param_passes(self):
        url = self._url(f"/api/projects?token={self.TOKEN}")
        with urllib.request.urlopen(url, timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)

    def test_post_with_missing_token_yields_401(self):
        req = urllib.request.Request(
            self._url("/api/projects"),
            data=json.dumps({"path": "/tmp/x", "label": "y"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5.0)
        self.assertEqual(ctx.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
