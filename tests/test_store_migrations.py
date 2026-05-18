"""Tests for the schema-versioning skeleton added in Phase 3b.

The migrations machinery is intentionally minimal: a `schema_version`
table, a forward-only `MIGRATIONS` list, and an `init_db` that records
any unrecorded versions. These tests pin the contract so future column
adds (Phase 3c projects table, etc.) can land confidently.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class TestStoreMigrations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "orchestrator.db"
        self._patches = [patch("store.DB_PATH", self.db_path)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_init_db_records_latest_schema_version(self):
        import store
        store.init_db()
        expected = max(v for v, _, _ in store.MIGRATIONS)
        self.assertEqual(store.get_schema_version(), expected)

    def test_init_db_is_idempotent(self):
        import store
        store.init_db()
        store.init_db()
        store.init_db()
        with store.conn() as c:
            rows = c.execute(
                "SELECT version FROM schema_version "
                "ORDER BY version").fetchall()
        versions = [r["version"] for r in rows]
        expected = sorted(v for v, _, _ in store.MIGRATIONS)
        self.assertEqual(versions, expected)

    def test_get_schema_version_on_empty_db_returns_zero(self):
        import store
        self.assertEqual(store.get_schema_version(), 0)

    def test_new_migration_gets_applied_on_next_init(self):
        import store
        store.init_db()
        baseline = store.get_schema_version()

        new_version = baseline + 100  # pick something well past current
        new_migration = (new_version, "test add a column",
                         "ALTER TABLE tasks ADD COLUMN test_col TEXT")
        with patch.object(
                store, "MIGRATIONS", store.MIGRATIONS + [new_migration]):
            store.init_db()

        self.assertEqual(store.get_schema_version(), new_version)
        with store.conn() as c:
            cols = {r[1] for r in c.execute("PRAGMA table_info(tasks)")}
        self.assertIn("test_col", cols)


if __name__ == "__main__":
    unittest.main()
