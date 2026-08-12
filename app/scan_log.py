"""Simple append-only scan/download queue log."""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path


class ScanLogger:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def info(self, message: str) -> None:
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {message}\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)


class NullScanLogger:
    def info(self, message: str) -> None:
        return


def create_scan_logger(config: dict, *, base_dir: Path) -> ScanLogger | NullScanLogger:
    raw = str(config.get("log_path") or "").strip()
    if not raw:
        return NullScanLogger()
    path = Path(raw)
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return ScanLogger(path)
