"""Tests for the Phase 3c projects API.

Covers the data-layer helpers in `store.py` (list/get/create/delete/
find_by_path/update) and the HTTP endpoints in `dashboard.server`
(GET /api/projects, GET /api/projects/<id>, POST /api/projects,
DELETE /api/projects/<id>).
"""
import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


class TestProjectStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "orchestrator.db"
        self._patches = [patch("store.DB_PATH", self.db_path)]
        for p in self._patches:
            p.start()
        import store
        store.init_db()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_create_and_list_projects(self):
        import store
        pid = store.create_project(path="/tmp/proj1", label="Proj One")
        projects = store.list_projects()
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["id"], pid)
        self.assertEqual(projects[0]["label"], "Proj One")
        self.assertEqual(projects[0]["path"], "/tmp/proj1")

    def test_find_by_path(self):
        import store
        pid = store.create_project(path="/tmp/proj1", label="P1")
        found = store.find_project_by_path("/tmp/proj1")
        self.assertEqual(found["id"], pid)
        self.assertIsNone(store.find_project_by_path("/nowhere"))

    def test_delete_project(self):
        import store
        pid = store.create_project(path="/tmp/proj1", label="P1")
        store.delete_project(pid)
        self.assertIsNone(store.get_project(pid))
        self.assertEqual(store.list_projects(), [])

    def test_update_project(self):
        import store
        pid = store.create_project(path="/tmp/proj1", label="P1")
        store.update_project(pid, label="P1 renamed",
                             default_auto_commit=True)
        proj = store.get_project(pid)
        self.assertEqual(proj["label"], "P1 renamed")
        self.assertEqual(proj["default_auto_commit"], 1)

    def test_create_task_with_project_id(self):
        import store
        pid = store.create_project(path="/tmp/proj1", label="P1")
        tid = store.create_task(
            description="hi", token_budget=1000,
            agent_slot_budget=5, max_depth=2, project_id=pid,
        )
        task = store.get_task(tid)
        self.assertEqual(task["project_id"], pid)


class TestProjectsHttpApi(unittest.TestCase):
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
        from dashboard.server import Handler
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5.0)
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            self._url(path),
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read())

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(
                self._url(path), timeout=5.0) as resp:
            return json.loads(resp.read())

    def _delete(self, path: str) -> dict:
        req = urllib.request.Request(
            self._url(path), method="DELETE")
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read())

    def test_create_list_delete_project_flow(self):
        # Initially empty.
        listing = self._get("/api/projects")
        self.assertEqual(listing["projects"], [])

        # Create one.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as proj:
            created = self._post("/api/projects", {
                "path": proj,
                "label": "Test project",
                "default_engine": "claude",
                "default_auto_commit": True,
            })
            self.assertTrue(created["ok"])
            pid = created["project_id"]
            self.assertEqual(created["project"]["label"], "Test project")
            self.assertEqual(created["project"]["default_auto_commit"], 1)

            # List shows it.
            listing = self._get("/api/projects")
            self.assertEqual(len(listing["projects"]), 1)
            self.assertEqual(listing["projects"][0]["id"], pid)

            # Get by id.
            single = self._get(f"/api/projects/{pid}")
            self.assertEqual(single["label"], "Test project")

            # Duplicate path is rejected.
            dup = self._post("/api/projects", {
                "path": proj,
                "label": "duplicate",
            })
            self.assertFalse(dup["ok"])
            self.assertIn("already registered", dup["error"])

            # Delete.
            deleted = self._delete(f"/api/projects/{pid}")
            self.assertTrue(deleted["ok"])
            self.assertEqual(deleted["deleted_project_id"], pid)

            listing = self._get("/api/projects")
            self.assertEqual(listing["projects"], [])

    def test_create_project_requires_path_and_label(self):
        res = self._post("/api/projects", {"path": "/tmp/x"})
        self.assertFalse(res["ok"])
        self.assertIn("path and label required", res["error"])


if __name__ == "__main__":
    unittest.main()
