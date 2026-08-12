"""Shared download queue with limited concurrency."""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

from app.delay import sleep_ms
from app.http_client import HttpClient
from app.jobs import JobStore
from app.models import download_key, utc_now_iso
from app.state_store import StateStore


@dataclass
class DownloadItem:
    id: str
    entry_point_id: str
    job_id: str
    source_url: str
    dest_path: str
    site: str
    thread_key: str
    filename: str
    content_type: str = "unknown"
    meta: dict[str, Any] = field(default_factory=dict)
    key: str = ""


class DownloadManager:
    def __init__(
        self,
        *,
        store: StateStore,
        jobs: JobStore,
        output_dir: Path,
        workers: int,
        http_client: HttpClient,
        download_delay_ms: int = 0,
    ) -> None:
        self._store = store
        self._jobs = jobs
        self._output_dir = Path(output_dir)
        self._http = http_client
        self._download_delay_ms = max(0, int(download_delay_ms))
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, int(workers)),
            thread_name_prefix="dl",
        )
        self._lock = threading.RLock()
        self._inflight_keys: set[str] = set()
        self._rate_lock = threading.Lock()

    def set_download_delay_ms(self, delay_ms: int) -> None:
        self._download_delay_ms = max(0, int(delay_ms))

    def is_done_or_exists(self, item: DownloadItem) -> bool:
        key = item.key or download_key(
            md5=(item.meta or {}).get("md5"),
            source_url=item.source_url,
        )
        record = self._store.get_download(key)
        dest = self._output_dir / item.dest_path
        if record and record.get("status") == "done" and dest.is_file():
            return True
        if dest.is_file() and dest.stat().st_size > 0:
            self._store.upsert_download(
                key,
                {
                    "source_url": item.source_url,
                    "dest_path": item.dest_path,
                    "status": "done",
                    "bytes": dest.stat().st_size,
                    "updated_at": utc_now_iso(),
                    "meta": item.meta,
                },
            )
            return True
        return False

    def enqueue(self, item: DownloadItem) -> bool:
        key = item.key or download_key(
            md5=(item.meta or {}).get("md5"),
            source_url=item.source_url,
        )
        item.key = key

        if self.is_done_or_exists(item):
            self._jobs.bump(item.job_id, skipped=1)
            self._jobs.try_finish_if_idle(item.job_id)
            return False

        with self._lock:
            if key in self._inflight_keys:
                self._jobs.bump(item.job_id, skipped=1)
                self._jobs.try_finish_if_idle(item.job_id)
                return False
            self._inflight_keys.add(key)

        self._jobs.bump(item.job_id, queued=1, pending=1)
        self._executor.submit(self._download_one, item)
        return True

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _wait_download_delay(self) -> None:
        delay_ms = self._download_delay_ms
        if delay_ms <= 0:
            return
        with self._rate_lock:
            sleep_ms(delay_ms)

    def _download_one(self, item: DownloadItem) -> None:
        key = item.key
        dest = self._output_dir / item.dest_path
        tmp_path = dest.with_suffix(dest.suffix + ".part")

        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            self._wait_download_delay()
            data = self._http.request(item.source_url)

            with open(tmp_path, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, dest)

            self._store.upsert_download(
                key,
                {
                    "source_url": item.source_url,
                    "dest_path": item.dest_path,
                    "status": "done",
                    "bytes": len(data),
                    "updated_at": utc_now_iso(),
                    "meta": item.meta,
                },
            )
            self._jobs.bump(item.job_id, downloaded=1, pending=-1)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            self._store.upsert_download(
                key,
                {
                    "source_url": item.source_url,
                    "dest_path": item.dest_path,
                    "status": "failed",
                    "bytes": 0,
                    "updated_at": utc_now_iso(),
                    "error": str(exc),
                    "meta": item.meta,
                },
            )
            self._jobs.bump(item.job_id, failed=1, pending=-1)
        finally:
            with self._lock:
                self._inflight_keys.discard(key)
            self._jobs.try_finish_if_idle(item.job_id)
