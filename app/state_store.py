"""Atomic read/write helpers for state.json."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from app.state_migrations import empty_state, migrate_state


DEFAULT_STATE: dict[str, Any] = empty_state()


class StateStore:
    def __init__(self, state_path: Path | str) -> None:
        self.path = Path(state_path)
        self._lock = threading.RLock()

    def ensure_exists(self) -> None:
        with self._lock:
            if self.path.is_file():
                self.load()
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(DEFAULT_STATE)

    def load(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.is_file():
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._write(DEFAULT_STATE)
                return dict(DEFAULT_STATE)

            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)

            migrated, changed = migrate_state(data)
            if changed:
                self._backup_before_migration()
                self._write(migrated)
            return migrated

    def save(self, data: dict[str, Any]) -> None:
        with self._lock:
            normalized, _ = migrate_state(data)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(normalized)

    def update(self, mutator: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        with self._lock:
            state = self.load()
            mutator(state)
            self.save(state)
            return state

    def list_entry_points(self) -> list[dict[str, Any]]:
        return list(self.load()["entry_points"])

    def get_entry_point(self, entry_id: str) -> dict[str, Any] | None:
        for item in self.list_entry_points():
            if item.get("id") == entry_id:
                return item
        return None

    def add_entry_point(self, entry: dict[str, Any]) -> dict[str, Any]:
        def mutator(state: dict[str, Any]) -> None:
            state["entry_points"].append(entry)

        self.update(mutator)
        return entry

    def update_entry_point(
        self,
        entry_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any] | None:
        allowed = ("url", "lookback_hours", "path_mode")
        updates = {key: fields[key] for key in allowed if key in fields}
        if not updates:
            return self.get_entry_point(entry_id)

        found: dict[str, Any] = {"entry": None}

        def mutator(state: dict[str, Any]) -> None:
            for item in state["entry_points"]:
                if item.get("id") != entry_id:
                    continue
                item.update(updates)
                found["entry"] = dict(item)
                break

        self.update(mutator)
        return found["entry"]

    def delete_entry_point(self, entry_id: str) -> bool:
        deleted = {"ok": False}

        def mutator(state: dict[str, Any]) -> None:
            before = len(state["entry_points"])
            state["entry_points"] = [
                item for item in state["entry_points"] if item.get("id") != entry_id
            ]
            deleted["ok"] = len(state["entry_points"]) != before

        self.update(mutator)
        return bool(deleted["ok"])

    def get_download(self, key: str) -> dict[str, Any] | None:
        return self.load()["downloads"].get(key)

    def upsert_download(self, key: str, record: dict[str, Any]) -> None:
        def mutator(state: dict[str, Any]) -> None:
            state["downloads"][key] = record

        self.update(mutator)

    def upsert_job(self, job_id: str, record: dict[str, Any]) -> None:
        def mutator(state: dict[str, Any]) -> None:
            state["jobs"][job_id] = record

        self.update(mutator)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self.load()["jobs"].get(job_id)

    def list_jobs(self) -> dict[str, Any]:
        return dict(self.load()["jobs"])

    def _backup_before_migration(self) -> None:
        if not self.path.is_file():
            return
        backup = self.path.with_suffix(self.path.suffix + ".bak")
        shutil.copy2(self.path, backup)

    def _write(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        directory = self.path.parent
        directory.mkdir(parents=True, exist_ok=True)

        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(directory),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
