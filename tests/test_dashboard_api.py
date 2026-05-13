"""HTTP endpoint regression tests for dashboard.py."""
import http.client
import json
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from dashboard import Handler
from dashboard import store as dashboard_store
from store import SCHEMA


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

    def test_dashboard_summary_handles_missing_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "missing.db"
            with patch.object(dashboard_store, "DB_PATH", db_path):
                status, data = self.request("GET", "/api/dashboard/summary")

        self.assertEqual(status, 200)
        self.assertEqual(data["counts"]["total_tasks"], 0)
        self.assertEqual(data["counts"]["active_agents"], 0)
        self.assertEqual(data["recent_tasks"], [])
        self.assertEqual(len(data["trend"]), 7)

    def test_dashboard_summary_aggregates_tasks_agents_and_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "orchestrator.db"
            self._write_summary_fixture(db_path)
            with patch.object(dashboard_store, "DB_PATH", db_path):
                status, data = self.request("GET", "/api/dashboard/summary")

        self.assertEqual(status, 200)
        self.assertEqual(data["counts"]["total_tasks"], 3)
        self.assertEqual(data["counts"]["running_tasks"], 1)
        self.assertEqual(data["counts"]["completed_tasks"], 1)
        self.assertEqual(data["counts"]["blocked_tasks"], 1)
        self.assertEqual(data["counts"]["active_agents"], 1)
        self.assertEqual(data["status_counts"]["running"], 1)
        self.assertEqual(data["status_counts"]["done"], 1)
        self.assertEqual(data["status_counts"]["failed"], 1)
        self.assertEqual(data["active_tasks"][0]["agents"][0]["role"], "worker")
        self.assertTrue(any(e["kind"] == "agent_started" for e in data["recent_events"]))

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

    def test_autonomy_start_rejects_dirty_repo_before_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", str(repo)], check=True,
                           capture_output=True, text=True, timeout=30)
            (repo / "user_work.txt").write_text("uncommitted\n",
                                                encoding="utf-8")

            status, data = self.request(
                "POST",
                "/api/autonomy/start",
                {"project_dir": str(repo), "max_iterations": 1,
                 "interval_seconds": 10},
            )
            _, auto = self.request("GET", "/api/autonomy/status")

        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertTrue(data["blocking"])
        self.assertEqual(data["kind"], "dirty")
        self.assertFalse(auto["running"])

    def _write_summary_fixture(self, db_path: Path) -> None:
        now = time.time()
        con = sqlite3.connect(db_path)
        try:
            con.executescript(SCHEMA)
            con.executemany(
                """INSERT INTO tasks
                   (id, parent_task_id, description, status, complexity_score,
                    initial_complexity, topology, dispatch_decision,
                    token_budget, tokens_used, agent_slot_budget,
                    agent_slots_used, max_depth, created_at, updated_at, result)
                   VALUES (?, NULL, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    ("task_run", "Running task", "running", 5.0, 5.0, "team",
                     1000, 100, 4, 1, 3, now - 30, now - 5, None),
                    ("task_done", "Done task", "done", 2.0, 2.0, "single_agent",
                     1000, 80, 4, 1, 3, now - 200, now - 100, "finished"),
                    ("task_fail", "Failed task", "failed", 8.0, 8.0, "team",
                     1000, 250, 4, 2, 3, now - 500, now - 300, "failed"),
                ],
            )
            con.executemany(
                """INSERT INTO agents
                   (id, task_id, parent_agent_id, role, depth, status, pid,
                    workdir, tokens_used, last_heartbeat, created_at, finished_at)
                   VALUES (?, ?, NULL, ?, ?, ?, NULL, NULL, ?, ?, ?, ?)""",
                [
                    ("agent_active", "task_run", "worker", 1, "running",
                     25, now - 4, now - 30, None),
                    ("agent_done", "task_done", "solo", 0, "done",
                     80, now - 110, now - 200, now - 100),
                ],
            )
            con.execute(
                """INSERT INTO events (ts, task_id, agent_id, kind, payload)
                   VALUES (?, ?, ?, ?, ?)""",
                (now - 3, "task_run", "agent_active", "agent_started",
                 json.dumps({"role": "worker"})),
            )
            con.commit()
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
