"""Load/save application configuration from config.json."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


REQUIRED_KEYS = (
    "host",
    "port",
    "state_path",
    "static_dir",
    "output_dir",
    "default_lookback_hours",
    "min_lookback_hours",
    "max_lookback_hours",
    "open_browser",
    "download_workers",
    "http_timeout_sec",
    "http_user_agent",
    "request_delay_ms",
    "download_delay_ms",
    "media_extensions",
    "cookies_path",
    "log_path",
)

EDITABLE_SETTINGS_KEYS = (
    "http_user_agent",
    "request_delay_ms",
    "download_delay_ms",
)


def load_config(config_path: Path | str) -> dict[str, Any]:
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"Config not found: {path}")

    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    missing = [key for key in REQUIRED_KEYS if key not in data]
    if missing:
        raise ValueError(f"Config missing keys: {', '.join(missing)}")

    return data


def save_config(config_path: Path | str, data: dict[str, Any]) -> None:
    path = Path(config_path)
    missing = [key for key in REQUIRED_KEYS if key not in data]
    if missing:
        raise ValueError(f"Config missing keys: {', '.join(missing)}")

    # Persist only known JSON-serializable keys (ignore runtime objects).
    serializable = {key: data[key] for key in REQUIRED_KEYS}
    payload = json.dumps(serializable, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def resolve_path(base_dir: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute():
        return path
    return (base_dir / path).resolve()


def validate_settings_update(payload: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}

    if "http_user_agent" in payload:
        ua = str(payload.get("http_user_agent") or "").strip()
        if not ua:
            raise ValueError("http_user_agent must not be empty")
        updates["http_user_agent"] = ua

    if "request_delay_ms" in payload:
        updates["request_delay_ms"] = _non_negative_int(
            payload.get("request_delay_ms"),
            field="request_delay_ms",
        )

    if "download_delay_ms" in payload:
        updates["download_delay_ms"] = _non_negative_int(
            payload.get("download_delay_ms"),
            field="download_delay_ms",
        )

    if not updates:
        raise ValueError("No editable settings provided")

    return updates


def _non_negative_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field} must be an integer >= 0")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer >= 0") from exc
    if number < 0:
        raise ValueError(f"{field} must be an integer >= 0")
    return number
