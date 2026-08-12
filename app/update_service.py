"""Orchestrates entry-point update jobs."""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from app.download_manager import DownloadManager
from app.grabbers.registry import GrabberRegistry
from app.http_client import HttpClient
from app.jobs import JobStore
from app.models import utc_now_iso
from app.state_store import StateStore


class UpdateService:
    def __init__(
        self,
        *,
        store: StateStore,
        jobs: JobStore,
        download_manager: DownloadManager,
        registry: GrabberRegistry,
        config: dict[str, Any],
        http_client: HttpClient,
    ) -> None:
        self._store = store
        self._jobs = jobs
        self._download_manager = download_manager
        self._registry = registry
        self._config = config
        self._http_client = http_client
        self._scan_lock = threading.Lock()

    def start_update(self, entry_point_id: str) -> dict[str, Any]:
        entry = self._store.get_entry_point(entry_point_id)
        if entry is None:
            raise ValueError("Entry point not found")

        grabber = self._registry.resolve(entry["url"])
        job = self._jobs.create(entry_point_id)

        thread = threading.Thread(
            target=self._run_job,
            args=(job["id"], entry, grabber),
            name=f"update-{entry_point_id[:8]}",
            daemon=True,
        )
        thread.start()
        return job

    def start_update_all(self) -> dict[str, Any]:
        started: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        errors: list[dict[str, str]] = []

        for entry in self._store.list_entry_points():
            entry_id = str(entry.get("id") or "")
            if not entry_id:
                continue
            try:
                job = self.start_update(entry_id)
                started.append(job)
            except ValueError as exc:
                message = str(exc)
                if "already running" in message.lower():
                    skipped.append({"entry_point_id": entry_id, "reason": message})
                else:
                    errors.append({"entry_point_id": entry_id, "error": message})

        return {
            "started": started,
            "skipped": skipped,
            "errors": errors,
            "started_count": len(started),
            "skipped_count": len(skipped),
            "error_count": len(errors),
        }

    def _run_job(self, job_id: str, entry: dict[str, Any], grabber: Any) -> None:
        try:
            runtime_config = dict(self._config)
            runtime_config["http_client"] = self._http_client
            self._jobs.update(
                job_id,
                phase="queued",
                message="Waiting for grabber…",
            )
            with self._scan_lock:
                scan_date = datetime.now().strftime("%Y-%m-%d")
                runtime_config["scan_date"] = scan_date
                log = runtime_config.get("scan_logger")
                if log is not None:
                    log.info(
                        f"job={job_id} start scan entry={entry.get('id')} "
                        f"url={entry.get('url')} path_mode={entry.get('path_mode', 'nested')} "
                        f"lookback_h={entry.get('lookback_hours')} date={scan_date}"
                    )
                self._jobs.update(
                    job_id,
                    phase="scanning",
                    message=f"Scanning… ({scan_date})",
                )
                grabber.scan(
                    entry_point=entry,
                    job_id=job_id,
                    download_manager=self._download_manager,
                    jobs=self._jobs,
                    config=runtime_config,
                )
            job = self._jobs.get(job_id)
            if job is None:
                return

            pending = int(job.get("pending", 0))
            queued = int(job.get("queued", 0))
            downloaded = int(job.get("downloaded", 0))
            failed = int(job.get("failed", 0))

            if pending > 0:
                self._jobs.update(
                    job_id,
                    phase="downloading",
                    message="Downloading…",
                )
                self._jobs.try_finish_if_idle(job_id)
                return

            if queued > 0 or downloaded > 0 or failed > 0:
                self._jobs.update(
                    job_id,
                    status="done",
                    phase="downloading",
                    finished_at=utc_now_iso(),
                    message="Completed",
                )
                return

            self._jobs.update(
                job_id,
                status="done",
                phase="downloading",
                finished_at=utc_now_iso(),
                message="Nothing new to download",
            )
        except Exception as exc:  # noqa: BLE001 - surface to UI
            self._jobs.update(
                job_id,
                status="error",
                finished_at=utc_now_iso(),
                message=str(exc),
            )
