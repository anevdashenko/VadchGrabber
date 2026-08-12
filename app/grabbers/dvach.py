"""2ch.org (Makaba) grabber via catalog/thread JSON API."""

from __future__ import annotations

import json
import re
import time
from html import unescape
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from uuid import uuid4

from app.download_manager import DownloadItem, DownloadManager
from app.grabbers.base import is_media_filename
from app.http_client import HttpClient
from app.jobs import JobStore
from app.models import download_key, guess_content_type, sanitize_path_part
from app.path_layout import build_dest_path, default_path_mode
from app.scan_log import NullScanLogger


_TAG_RE = re.compile(r"<[^>]+>")
_BOARD_RE = re.compile(r"^/([a-z0-9]+)/?(?:index\.html)?$", re.I)
_THREAD_RE = re.compile(
    r"^/([a-z0-9]+)/res/(\d+)(?:\.html|\.json)?/?$",
    re.I,
)


class DvachGrabber:
    name = "dvach"
    domains = ("2ch.org", "www.2ch.org")

    def supports(self, url: str) -> bool:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        return host == "2ch.org"

    def scan(
        self,
        *,
        entry_point: dict[str, Any],
        job_id: str,
        download_manager: DownloadManager,
        jobs: JobStore,
        config: dict[str, Any],
    ) -> None:
        url = entry_point["url"]
        lookback_hours = int(entry_point["lookback_hours"])
        delay_ms = int(config["request_delay_ms"])
        extensions = list(config["media_extensions"])
        cutoff = int(time.time()) - lookback_hours * 3600
        http_client = config.get("http_client")
        if not isinstance(http_client, HttpClient):
            raise ValueError("http_client is not configured")
        path_mode = default_path_mode(entry_point)
        scan_date = str(config.get("scan_date") or "")
        log = config.get("scan_logger") or NullScanLogger()

        board, thread_num = self._parse_target(url)
        base = "https://2ch.org"
        log.info(f"dvach scan begin board={board} lookback_h={lookback_hours}")

        if thread_num is not None:
            thread_ids = [thread_num]
        else:
            catalog = http_client.get_json(f"{base}/{board}/catalog.json")
            thread_ids = []
            for thread in catalog.get("threads") or []:
                ts = int(thread.get("lasthit") or thread.get("timestamp") or 0)
                if ts >= cutoff:
                    thread_ids.append(int(thread["num"]))
            self._sleep(delay_ms)

        jobs.update(job_id, message=f"Scanning {len(thread_ids)} thread(s)")

        for thread_id in thread_ids:
            try:
                thread_data = http_client.get_json(
                    f"{base}/{board}/res/{thread_id}.json"
                )
            except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                jobs.bump(job_id, failed=1)
                jobs.update(job_id, message=f"Thread {thread_id} failed: {exc}")
                self._sleep(delay_ms)
                continue

            posts = []
            threads = thread_data.get("threads") or []
            if threads:
                posts = threads[0].get("posts") or []

            subject = ""
            if posts:
                subject = self._plain_text(posts[0].get("subject") or "")
                if not subject:
                    subject = self._plain_text(posts[0].get("comment") or "")[:60]

            thread_folder = f"{thread_id}_{sanitize_path_part(subject)}"
            site = "2ch.org"

            for post in posts:
                post_num = post.get("num")
                files = post.get("files") or []
                if not files:
                    continue
                for file_info in files:
                    path = file_info.get("path") or ""
                    name = file_info.get("name") or file_info.get("displayname") or ""
                    if not path or not name:
                        continue
                    if not is_media_filename(name, extensions):
                        continue

                    source_url = urljoin(base, path)
                    md5 = file_info.get("md5")
                    key = download_key(md5=md5, source_url=source_url)
                    nested_path = f"{site}/{board}/{thread_folder}/content/{name}"
                    dest_path = build_dest_path(
                        path_mode,
                        nested_path=nested_path,
                        filename=name,
                        scan_date=scan_date,
                        site=site,
                        uniq_prefix=str(thread_id),
                    )
                    item = DownloadItem(
                        id=str(uuid4()),
                        entry_point_id=entry_point["id"],
                        job_id=job_id,
                        source_url=source_url,
                        dest_path=dest_path,
                        site=site,
                        thread_key=f"{board}/{thread_id}",
                        filename=name,
                        content_type=guess_content_type(name),
                        meta={
                            "board": board,
                            "thread_num": thread_id,
                            "post_num": post_num,
                            "md5": md5,
                        },
                        key=key,
                    )
                    jobs.bump(job_id, found=1)
                    download_manager.enqueue(item)
                    log.info(
                        f"dvach queue thread={thread_id} post={post_num} "
                        f"src={source_url} dest={dest_path}"
                    )

            self._sleep(delay_ms)

        log.info(f"dvach scan end board={board}")

    def _parse_target(self, url: str) -> tuple[str, int | None]:
        parsed = urlparse(url)
        path = parsed.path or "/"

        match = _THREAD_RE.match(path)
        if match:
            return match.group(1).lower(), int(match.group(2))

        match = _BOARD_RE.match(path)
        if match:
            return match.group(1).lower(), None

        # Also accept /b/page.html style — treat as board index.
        parts = [p for p in path.split("/") if p]
        if parts:
            board = parts[0].lower()
            if re.fullmatch(r"[a-z0-9]+", board):
                if len(parts) >= 3 and parts[1].lower() == "res":
                    num = parts[2].split(".")[0]
                    if num.isdigit():
                        return board, int(num)
                return board, None

        raise ValueError(f"Unsupported 2ch URL path: {path}")

    @staticmethod
    def _plain_text(value: str) -> str:
        text = _TAG_RE.sub(" ", unescape(value or ""))
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _sleep(delay_ms: int) -> None:
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
