from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.models import create_entry_point
from app.state_store import StateStore


class EntryPointUpdateTests(unittest.TestCase):
    def test_update_entry_point_changes_fields_keeps_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = StateStore(Path(temp_dir) / "state.json")
            store.ensure_exists()
            entry = create_entry_point(
                "https://old.reddit.com/r/python/",
                24,
                path_mode="nested",
            )
            store.add_entry_point(entry)

            updated = store.update_entry_point(
                entry["id"],
                {
                    "url": "https://old.reddit.com/r/golang/",
                    "lookback_hours": 48,
                    "path_mode": "flat_by_scan_date",
                },
            )

            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated["id"], entry["id"])
            self.assertEqual(updated["created_at"], entry["created_at"])
            self.assertEqual(updated["url"], "https://old.reddit.com/r/golang/")
            self.assertEqual(updated["lookback_hours"], 48)
            self.assertEqual(updated["path_mode"], "flat_by_scan_date")

            persisted = store.get_entry_point(entry["id"])
            self.assertEqual(persisted, updated)

    def test_update_missing_entry_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = StateStore(Path(temp_dir) / "state.json")
            store.ensure_exists()
            result = store.update_entry_point(
                "missing-id",
                {"url": "https://example.com", "lookback_hours": 1, "path_mode": "nested"},
            )
            self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
