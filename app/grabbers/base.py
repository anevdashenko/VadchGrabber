"""Grabber interfaces."""

from __future__ import annotations

from typing import Any, Protocol

from app.download_manager import DownloadItem, DownloadManager
from app.jobs import JobStore


class Grabber(Protocol):
    name: str
    domains: tuple[str, ...]

    def supports(self, url: str) -> bool: ...

    def scan(
        self,
        *,
        entry_point: dict[str, Any],
        job_id: str,
        download_manager: DownloadManager,
        jobs: JobStore,
        config: dict[str, Any],
    ) -> None: ...


def is_media_filename(filename: str, extensions: list[str]) -> bool:
    lower = filename.lower()
    return any(lower.endswith(ext.lower()) for ext in extensions)
