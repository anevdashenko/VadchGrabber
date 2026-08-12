"""In-memory job tracking with persistence to state.json."""

from __future__ import annotations

import threading
from copy import deepcopy
from typing import Any
from uuid import uuid4

from app.models import utc_now_iso
from app.state_store import StateStore


class JobStore:
    def __init__(self, store: StateStore) -> None:
        self._store = store
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._entry_active: dict[str, str] = {}

        for job_id, job in store.list_jobs().items():
            self._jobs[job_id] = dict(job)
            if job.get("status") == "running":
                # Recover interrupted jobs as error on restart.
                job = dict(job)
                job["status"] = "error"
                job["message"] = "Interrupted by restart"
                job["finished_at"] = utc_now_iso()
                self._jobs[job_id] = job
                store.upsert_job(job_id, job)

    def create(self, entry_point_id: str) -> dict[str, Any]:
        with self._lock:
            existing = self._entry_active.get(entry_point_id)
            if existing:
                current = self._jobs.get(existing)
                if current and current.get("status") == "running":
                    raise ValueError("Update already running for this entry point")

            job_id = str(uuid4())
            job = {
                "id": job_id,
                "entry_point_id": entry_point_id,
                "status": "running",
                "phase": "scanning",
                "found": 0,
                "queued": 0,
                "downloaded": 0,
                "skipped": 0,
                "failed": 0,
                "pending": 0,
                "message": "",
                "started_at": utc_now_iso(),
                "finished_at": None,
            }
            self._jobs[job_id] = job
            self._entry_active[entry_point_id] = job_id
            self._store.upsert_job(job_id, job)
            return deepcopy(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return deepcopy(job) if job else None

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            return [deepcopy(job) for job in self._jobs.values()]

    def active_for_entry(self, entry_point_id: str) -> dict[str, Any] | None:
        with self._lock:
            job_id = self._entry_active.get(entry_point_id)
            if not job_id:
                return None
            job = self._jobs.get(job_id)
            if not job or job.get("status") != "running":
                return None
            return deepcopy(job)

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            job.update(fields)
            self._jobs[job_id] = job
            if job.get("status") in ("done", "error"):
                entry_id = job.get("entry_point_id")
                if entry_id and self._entry_active.get(entry_id) == job_id:
                    self._entry_active.pop(entry_id, None)
            self._store.upsert_job(job_id, job)
            return deepcopy(job)

    def bump(self, job_id: str, **deltas: int) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            for key, value in deltas.items():
                job[key] = int(job.get(key, 0)) + int(value)
            self._jobs[job_id] = job
            self._store.upsert_job(job_id, job)
            return deepcopy(job)

    def try_finish_if_idle(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.get("status") != "running":
                return deepcopy(job) if job else None
            if job.get("phase") != "downloading":
                return deepcopy(job)
            pending = int(job.get("pending", 0))
            if pending > 0:
                return deepcopy(job)
            job["status"] = "done"
            job["finished_at"] = utc_now_iso()
            if not job.get("message") or job.get("message") in (
                "Downloading…",
                "Scanning…",
            ):
                job["message"] = "Completed"
            entry_id = job.get("entry_point_id")
            if entry_id and self._entry_active.get(entry_id) == job_id:
                self._entry_active.pop(entry_id, None)
            self._store.upsert_job(job_id, job)
            return deepcopy(job)
