"""Apply editable settings from config.json into live runtime objects."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config_loader import save_config, validate_settings_update
from app.download_manager import DownloadManager
from app.http_client import HttpClient


class SettingsService:
    def __init__(
        self,
        *,
        config: dict[str, Any],
        config_path: Path,
        http_client: HttpClient,
        download_manager: DownloadManager,
    ) -> None:
        self._config = config
        self._config_path = Path(config_path)
        self._http_client = http_client
        self._download_manager = download_manager

    def public_config(self) -> dict[str, Any]:
        return {
            "default_lookback_hours": self._config["default_lookback_hours"],
            "min_lookback_hours": self._config["min_lookback_hours"],
            "max_lookback_hours": self._config["max_lookback_hours"],
            "download_workers": self._config["download_workers"],
            "http_user_agent": self._config["http_user_agent"],
            "request_delay_ms": self._config["request_delay_ms"],
            "download_delay_ms": self._config["download_delay_ms"],
        }

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        updates = validate_settings_update(payload)
        self._config.update(updates)
        save_config(self._config_path, self._config)

        if "http_user_agent" in updates:
            self._http_client.set_user_agent(str(updates["http_user_agent"]))
        if "download_delay_ms" in updates:
            self._download_manager.set_download_delay_ms(
                int(updates["download_delay_ms"])
            )

        return self.public_config()
