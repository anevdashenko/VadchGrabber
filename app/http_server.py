"""stdlib HTTP server for static files and entry-points API."""

from __future__ import annotations

import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from app.jobs import JobStore
from app.models import (
    create_entry_point,
    normalize_entry_url,
    validate_lookback_hours,
    validate_path_mode,
)
from app.settings_service import SettingsService
from app.state_store import StateStore
from app.update_service import UpdateService


def _parse_entry_fields(
    payload: dict[str, Any],
    *,
    config: dict[str, Any],
) -> dict[str, Any]:
    return {
        "url": normalize_entry_url(payload.get("url", "")),
        "lookback_hours": validate_lookback_hours(
            payload.get("lookback_hours", config["default_lookback_hours"]),
            min_hours=config["min_lookback_hours"],
            max_hours=config["max_lookback_hours"],
        ),
        "path_mode": validate_path_mode(payload.get("path_mode", "nested")),
    }

def create_handler(
    *,
    static_dir: Path,
    store: StateStore,
    jobs: JobStore,
    update_service: UpdateService,
    settings_service: SettingsService,
    config: dict[str, Any],
) -> type[BaseHTTPRequestHandler]:
    class AppHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/entry-points":
                entries = store.list_entry_points()
                enriched = []
                for entry in entries:
                    item = dict(entry)
                    active = jobs.active_for_entry(entry["id"])
                    item["active_job"] = active
                    enriched.append(item)
                self._send_json(HTTPStatus.OK, {"entry_points": enriched})
                return

            if path == "/api/jobs":
                self._send_json(HTTPStatus.OK, {"jobs": jobs.list_all()})
                return

            if path.startswith("/api/jobs/"):
                job_id = unquote(path[len("/api/jobs/") :]).strip("/")
                if not job_id or "/" in job_id:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid job id")
                    return
                job = jobs.get(job_id)
                if job is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Job not found")
                    return
                self._send_json(HTTPStatus.OK, job)
                return

            if path == "/api/config":
                self._send_json(HTTPStatus.OK, settings_service.public_config())
                return

            if path in ("/", "/index.html"):
                self._send_file(static_dir / "index.html")
                return

            if path.startswith("/static/"):
                relative = unquote(path[len("/static/") :])
                file_path = (static_dir / relative).resolve()
                if not self._is_under(static_dir, file_path):
                    self._send_error_json(HTTPStatus.FORBIDDEN, "Forbidden")
                    return
                self._send_file(file_path)
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/entry-points":
                try:
                    payload = self._read_json()
                    fields = _parse_entry_fields(payload, config=config)
                    entry = create_entry_point(
                        fields["url"],
                        fields["lookback_hours"],
                        path_mode=fields["path_mode"],
                    )
                    store.add_entry_point(entry)
                    self._send_json(HTTPStatus.CREATED, entry)
                except ValueError as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                except json.JSONDecodeError:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid JSON body")
                return

            if path == "/api/entry-points/update-all":
                result = update_service.start_update_all()
                self._send_json(HTTPStatus.ACCEPTED, result)
                return

            update_prefix = "/api/entry-points/"
            if path.startswith(update_prefix) and path.endswith("/update"):
                middle = unquote(path[len(update_prefix) : -len("/update")]).strip("/")
                if not middle or "/" in middle:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid entry id")
                    return
                try:
                    job = update_service.start_update(middle)
                    self._send_json(HTTPStatus.ACCEPTED, job)
                except ValueError as exc:
                    message = str(exc)
                    status = (
                        HTTPStatus.NOT_FOUND
                        if "not found" in message.lower()
                        else HTTPStatus.CONFLICT
                        if "already running" in message.lower()
                        else HTTPStatus.BAD_REQUEST
                    )
                    self._send_error_json(status, message)
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            entry_prefix = "/api/entry-points/"
            if path.startswith(entry_prefix):
                entry_id = unquote(path[len(entry_prefix) :]).strip("/")
                if not entry_id or "/" in entry_id:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid entry id")
                    return
                try:
                    payload = self._read_json()
                    fields = _parse_entry_fields(payload, config=config)
                    updated = store.update_entry_point(entry_id, fields)
                    if updated is None:
                        self._send_error_json(
                            HTTPStatus.NOT_FOUND, "Entry point not found"
                        )
                        return
                    self._send_json(HTTPStatus.OK, updated)
                except ValueError as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                except json.JSONDecodeError:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid JSON body")
                return

            if path != "/api/config":
                self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
                return
            try:
                payload = self._read_json()
                updated = settings_service.update(payload)
                self._send_json(HTTPStatus.OK, updated)
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            except json.JSONDecodeError:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid JSON body")
            except (OSError, TypeError) as exc:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
            except Exception as exc:  # noqa: BLE001
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            prefix = "/api/entry-points/"
            if not parsed.path.startswith(prefix):
                self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
                return

            entry_id = unquote(parsed.path[len(prefix) :]).strip("/")
            if not entry_id or "/" in entry_id:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid entry id")
                return

            deleted = store.delete_entry_point(entry_id)
            if not deleted:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Entry point not found")
                return

            self._send_json(HTTPStatus.OK, {"ok": True})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def _send_json(self, status: HTTPStatus, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(self, status: HTTPStatus, message: str) -> None:
            self._send_json(status, {"error": message})

        def _send_file(self, file_path: Path) -> None:
            if not file_path.is_file():
                self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
                return

            content_type, _ = mimetypes.guess_type(str(file_path))
            if content_type is None:
                content_type = "application/octet-stream"
            if content_type.startswith("text/") or content_type in (
                "application/javascript",
                "application/json",
            ):
                content_type = f"{content_type}; charset=utf-8"

            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        @staticmethod
        def _is_under(root: Path, candidate: Path) -> bool:
            try:
                candidate.relative_to(root.resolve())
                return True
            except ValueError:
                return False

    return AppHandler


def make_server(
    host: str,
    port: int,
    *,
    static_dir: Path,
    store: StateStore,
    jobs: JobStore,
    update_service: UpdateService,
    settings_service: SettingsService,
    config: dict[str, Any],
) -> ThreadingHTTPServer:
    handler = create_handler(
        static_dir=static_dir,
        store=store,
        jobs=jobs,
        update_service=update_service,
        settings_service=settings_service,
        config=config,
    )
    return ThreadingHTTPServer((host, port), handler)


def run_server(
    host: str,
    port: int,
    *,
    static_dir: Path,
    store: StateStore,
    jobs: JobStore,
    update_service: UpdateService,
    settings_service: SettingsService,
    config: dict[str, Any],
    on_ready: Callable[[str], None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> None:
    server = make_server(
        host,
        port,
        static_dir=static_dir,
        store=store,
        jobs=jobs,
        update_service=update_service,
        settings_service=settings_service,
        config=config,
    )
    url = f"http://{host}:{port}/"
    if on_ready is not None:
        on_ready(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()
        if on_shutdown is not None:
            on_shutdown()
