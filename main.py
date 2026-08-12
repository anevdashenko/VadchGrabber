"""vachGrabber entry point: start local admin UI server."""

from __future__ import annotations

import sys
import webbrowser
from pathlib import Path

from app.config_loader import load_config, resolve_path
from app.download_manager import DownloadManager
from app.grabbers import GrabberRegistry
from app.http_client import create_http_client
from app.http_server import run_server
from app.jobs import JobStore
from app.scan_log import create_scan_logger
from app.settings_service import SettingsService
from app.state_store import StateStore
from app.update_service import UpdateService


def main() -> int:
    root = Path(__file__).resolve().parent
    config_path = root / "config.json"

    try:
        config = load_config(config_path)
    except (OSError, ValueError, FileNotFoundError) as exc:
        print(f"Failed to load config: {exc}", file=sys.stderr)
        return 1

    state_path = resolve_path(root, config["state_path"])
    static_dir = resolve_path(root, config["static_dir"])
    output_dir = resolve_path(root, config["output_dir"])

    if not static_dir.is_dir():
        print(f"Static directory not found: {static_dir}", file=sys.stderr)
        return 1

    output_dir.mkdir(parents=True, exist_ok=True)

    http_client = create_http_client(config, base_dir=root)
    cookie_count = len(list(http_client.cookie_jar))
    scan_logger = create_scan_logger(config, base_dir=root)
    config["scan_logger"] = scan_logger
    config["resolved_output_dir"] = output_dir

    store = StateStore(state_path)
    store.ensure_exists()
    jobs = JobStore(store)
    download_manager = DownloadManager(
        store=store,
        jobs=jobs,
        output_dir=output_dir,
        workers=int(config["download_workers"]),
        http_client=http_client,
        download_delay_ms=int(config["download_delay_ms"]),
    )
    registry = GrabberRegistry()
    update_service = UpdateService(
        store=store,
        jobs=jobs,
        download_manager=download_manager,
        registry=registry,
        config=config,
        http_client=http_client,
    )
    settings_service = SettingsService(
        config=config,
        config_path=config_path,
        http_client=http_client,
        download_manager=download_manager,
    )

    host = str(config["host"])
    port = int(config["port"])

    def on_ready(url: str) -> None:
        print(f"vachGrabber admin UI: {url}")
        print(f"Output directory: {output_dir}")
        print(f"Cookies loaded: {cookie_count}")
        log_path = str(config.get("log_path") or "").strip()
        if log_path:
            print(f"Log file: {resolve_path(root, log_path)}")
        print("Press Ctrl+C to stop.")
        if config.get("open_browser", True):
            webbrowser.open(url)

    try:
        run_server(
            host,
            port,
            static_dir=static_dir,
            store=store,
            jobs=jobs,
            update_service=update_service,
            settings_service=settings_service,
            config=config,
            on_ready=on_ready,
            on_shutdown=download_manager.shutdown,
        )
    except OSError as exc:
        print(f"Failed to start server: {exc}", file=sys.stderr)
        download_manager.shutdown()
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
