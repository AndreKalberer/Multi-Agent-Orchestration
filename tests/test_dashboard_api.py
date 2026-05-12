"""HTTP endpoint regression tests for dashboard.py."""
import http.client
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from dashboard import Handler


class DashboardServerTest(unittest.TestCase):
    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever,
            daemon=True,
            name="dashboard-test-server",
        )
        self.thread.start()
        self.host, self.port = self.httpd.server_address

    def tearDown(self):
        self.httpd.shutdown()
        self.thread.join(timeout=5)
        self.httpd.server_close()

    def request(self, method: str, path: str, body: dict | None = None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = resp.read().decode("utf-8")
            parsed = json.loads(data) if data else None
            return resp.status, parsed
        finally:
            conn.close()

    def test_config_endpoint_reports_repo_dir(self):
        status, data = self.request("GET", "/api/config")

        self.assertEqual(status, 200)
        self.assertIn("repo_dir", data)
        self.assertTrue(Path(data["repo_dir"]).is_dir())

    def test_run_endpoint_rejects_blank_description(self):
        status, data = self.request("POST", "/api/run", {"description": "   "})

        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "description required")

    def test_ideas_generate_honors_dirty_repo_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", str(repo)], check=True,
                           capture_output=True, text=True, timeout=30)
            (repo / "user_work.txt").write_text("uncommitted\n",
                                                encoding="utf-8")

            status, data = self.request(
                "POST",
                "/api/ideas/generate",
                {"project_dir": str(repo), "engine": "codex"},
            )

        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertTrue(data["blocking"])
        self.assertEqual(data["kind"], "dirty")


if __name__ == "__main__":
    unittest.main()
