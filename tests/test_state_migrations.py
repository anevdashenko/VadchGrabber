from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.state_migrations import (
    CURRENT_STATE_VERSION,
    migrate_state,
    migrate_v0_to_v1,
)
from app.state_store import StateStore


class StateMigrationTests(unittest.TestCase):
    def test_legacy_unversioned_loads_as_v1(self) -> None:
        legacy = {
            "entry_points": [
                {
                    "id": "e1",
                    "url": "https://old.reddit.com/r/python/",
                    "lookback_hours": 12,
                    "created_at": "2026-08-12T00:00:00+00:00",
                }
            ],
            "downloads": {
                "sha1:abc": {
                    "source_url": "https://example.com/a.jpg",
                    "dest_path": "a.jpg",
                    "status": "done",
                }
            },
            "jobs": {},
        }

        migrated, changed = migrate_state(legacy)
        self.assertTrue(changed)
        self.assertEqual(migrated["version"], CURRENT_STATE_VERSION)
        self.assertEqual(migrated["entry_points"][0]["path_mode"], "nested")
        self.assertIn("sha1:abc", migrated["downloads"])

    def test_migrate_v0_repairs_invalid_path_mode(self) -> None:
        result = migrate_v0_to_v1(
            {
                "entry_points": [
                    {
                        "id": "e1",
                        "url": "https://example.com",
                        "lookback_hours": 1,
                        "path_mode": "weird",
                    }
                ],
                "downloads": {},
                "jobs": {},
            }
        )
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["entry_points"][0]["path_mode"], "nested")

    def test_newer_state_is_rejected(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            migrate_state({"version": CURRENT_STATE_VERSION + 5})
        self.assertIn("newer than supported", str(ctx.exception))

    def test_store_persists_migrated_version_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            path.write_text(
                json.dumps(
                    {
                        "entry_points": [],
                        "downloads": {"sha1:1": {"status": "done"}},
                        "jobs": {},
                    }
                ),
                encoding="utf-8",
            )
            store = StateStore(path)
            loaded = store.load()
            self.assertEqual(loaded["version"], CURRENT_STATE_VERSION)
            self.assertTrue(path.with_suffix(".json.bak").is_file())
            rewritten = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(rewritten["version"], CURRENT_STATE_VERSION)
            self.assertIn("sha1:1", rewritten["downloads"])

    def test_missing_migration_step_raises(self) -> None:
        with patch.dict("app.state_migrations.MIGRATIONS", {}, clear=True):
            with self.assertRaises(ValueError) as ctx:
                migrate_state({"entry_points": [], "downloads": {}, "jobs": {}})
            self.assertIn("No migration registered", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
