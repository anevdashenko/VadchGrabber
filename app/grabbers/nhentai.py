"""nhentai tag grabber via the public API v2."""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from uuid import uuid4

from app.download_manager import DownloadItem, DownloadManager
from app.grabbers.base import is_media_filename
from app.http_client import HttpClient
from app.jobs import JobStore
from app.models import download_key, guess_content_type, sanitize_path_part
from app.path_layout import build_dest_path, default_path_mode
from app.scan_log import NullScanLogger


_TAG_RE = re.compile(r"^/tag/([A-Za-z0-9][A-Za-z0-9_-]*)/?$", re.I)
_TYPE_EXTENSIONS = {
    "a": ".avif",
    "g": ".gif",
    "j": ".jpg",
    "p": ".png",
    "w": ".webp",
}
_KNOWN_EXTENSIONS = {".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"}


class NhentaiGrabber:
    name = "nhentai"
    domains = ("nhentai.net", "www.nhentai.net")

    def supports(self, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return host == "nhentai.net" and _TAG_RE.fullmatch(parsed.path or "") is not None

    def scan(
        self,
        *,
        entry_point: dict[str, Any],
        job_id: str,
        download_manager: DownloadManager,
        jobs: JobStore,
        config: dict[str, Any],
    ) -> None:
        http_client = config.get("http_client")
        if not isinstance(http_client, HttpClient):
            raise ValueError("http_client is not configured")

        slug = self._parse_tag(entry_point["url"])
        lookback_hours = int(entry_point["lookback_hours"])
        cutoff = int(time.time()) - lookback_hours * 3600
        extensions = list(config["media_extensions"])
        path_mode = default_path_mode(entry_point)
        scan_date = str(config.get("scan_date") or "")
        log = config.get("scan_logger") or NullScanLogger()
        image_server = self._get_image_server(http_client=http_client, log=log)
        tag_id = self._resolve_tag_id(slug, http_client=http_client)

        page = 1
        seen_ids: set[int] = set()
        log.info(
            f"nhentai scan begin tag={slug} tag_id={tag_id} "
            f"lookback_h={lookback_hours}"
        )

        while True:
            listing_url = self._listing_url(tag_id, page=page)
            jobs.update(job_id, message=f"Scanning nhentai tag {slug}, page {page}")
            log.info(f"nhentai listing page={page} url={listing_url}")
            try:
                listing = http_client.get_json(listing_url)
            except (HTTPError, URLError, TimeoutError, ValueError) as exc:
                raise ValueError(f"nhentai listing failed: {exc}") from exc

            galleries = self._listing_items(listing)
            if not galleries:
                break

            new_ids_on_page = 0
            stop = False
            for summary in galleries:
                gallery_id = self._gallery_id(summary)
                if gallery_id is None or gallery_id in seen_ids:
                    continue
                seen_ids.add(gallery_id)
                new_ids_on_page += 1

                summary_timestamp = self._upload_timestamp(summary)
                if summary_timestamp is not None and summary_timestamp < cutoff:
                    stop = True
                    break

                try:
                    detail = http_client.get_json(
                        f"https://nhentai.net/api/v2/galleries/{gallery_id}"
                    )
                    gallery = self._gallery_payload(detail)
                    timestamp = self._upload_timestamp(gallery)
                    if timestamp is not None and timestamp < cutoff:
                        stop = True
                        break
                    self._enqueue_gallery(
                        gallery=gallery,
                        gallery_id=gallery_id,
                        slug=slug,
                        entry_point=entry_point,
                        job_id=job_id,
                        download_manager=download_manager,
                        jobs=jobs,
                        extensions=extensions,
                        path_mode=path_mode,
                        scan_date=scan_date,
                        image_server=image_server,
                        log=log,
                    )
                except (HTTPError, URLError, TimeoutError, ValueError) as exc:
                    jobs.bump(job_id, failed=1)
                    jobs.update(job_id, message=f"Gallery {gallery_id} failed: {exc}")
                    log.info(f"nhentai gallery failed id={gallery_id} err={exc}")

            total_pages = self._total_pages(listing)
            if stop or new_ids_on_page == 0:
                break
            if total_pages is not None and page >= total_pages:
                break
            page += 1

        log.info(f"nhentai scan end tag={slug}")

    def _enqueue_gallery(
        self,
        *,
        gallery: dict[str, Any],
        gallery_id: int,
        slug: str,
        entry_point: dict[str, Any],
        job_id: str,
        download_manager: DownloadManager,
        jobs: JobStore,
        extensions: list[str],
        path_mode: str,
        scan_date: str,
        image_server: str,
        log: Any,
    ) -> None:
        title = self._gallery_title(gallery)
        folder = f"{gallery_id}_{sanitize_path_part(title, max_len=120)}"
        pages = self._gallery_pages(gallery)
        media_id = str(gallery.get("media_id") or gallery_id)
        width = max(3, len(str(max(1, len(pages)))))
        queued = 0

        for index, page_info in enumerate(pages, start=1):
            source_url = self._page_url(
                page_info,
                media_id=media_id,
                page_number=index,
                image_server=image_server,
            )
            if not source_url:
                log.info(f"nhentai skip unresolved page gallery={gallery_id} page={index}")
                continue

            suffix = PurePosixPath(urlparse(source_url).path).suffix.lower()
            if suffix not in _KNOWN_EXTENSIONS:
                suffix = self._page_extension(page_info)
            filename = f"{index:0{width}d}{suffix}"
            if not is_media_filename(filename, extensions):
                log.info(f"nhentai skip disabled extension url={source_url}")
                continue

            nested_path = (
                f"nhentai.net/tag/{sanitize_path_part(slug, max_len=80)}/"
                f"{folder}/content/{filename}"
            )
            dest_path = build_dest_path(
                path_mode,
                nested_path=nested_path,
                filename=filename,
                scan_date=scan_date,
                site="nhentai.net",
                uniq_prefix=str(gallery_id),
            )
            item = DownloadItem(
                id=str(uuid4()),
                entry_point_id=entry_point["id"],
                job_id=job_id,
                source_url=source_url,
                dest_path=dest_path,
                site="nhentai.net",
                thread_key=f"tag/{slug}/{gallery_id}",
                filename=filename,
                content_type=guess_content_type(filename),
                meta={
                    "tag": slug,
                    "gallery_id": gallery_id,
                    "title": title,
                    "page": index,
                },
                key=download_key(source_url=source_url),
            )
            jobs.bump(job_id, found=1)
            download_manager.enqueue(item)
            queued += 1
            log.info(
                f"nhentai queue gallery={gallery_id} page={index} "
                f"src={source_url} dest={dest_path}"
            )

        if queued == 0:
            log.info(f"nhentai gallery id={gallery_id} nothing queued")

    @staticmethod
    def _listing_url(tag_id: int, *, page: int) -> str:
        params = urlencode({"tag_id": str(tag_id), "sort": "date", "page": str(page)})
        return f"https://nhentai.net/api/v2/galleries/tagged?{params}"

    @staticmethod
    def _resolve_tag_id(slug: str, *, http_client: HttpClient) -> int:
        tag_url = f"https://nhentai.net/api/v2/tags/tag/{quote(slug, safe='-_')}"
        payload = http_client.get_json(tag_url)
        try:
            tag_id = int(payload.get("id"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"nhentai tag not found: {slug}") from exc
        if tag_id <= 0 or str(payload.get("type") or "tag").lower() != "tag":
            raise ValueError(f"nhentai tag not found: {slug}")
        return tag_id

    @staticmethod
    def _listing_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
        result = payload.get("result")
        if isinstance(result, dict):
            result = result.get("result") or result.get("galleries")
        if result is None:
            result = payload.get("galleries")
        if not isinstance(result, list):
            raise ValueError("nhentai listing has no result array")
        return [item for item in result if isinstance(item, dict)]

    @staticmethod
    def _total_pages(payload: dict[str, Any]) -> int | None:
        value: Any = payload.get("num_pages")
        if value is None and isinstance(payload.get("result"), dict):
            value = payload["result"].get("num_pages")
        try:
            pages = int(value)
        except (TypeError, ValueError):
            return None
        return pages if pages > 0 else None

    @staticmethod
    def _gallery_payload(payload: dict[str, Any]) -> dict[str, Any]:
        result = payload.get("result")
        if isinstance(result, dict):
            return result
        return payload

    @staticmethod
    def _gallery_id(gallery: dict[str, Any]) -> int | None:
        try:
            value = int(gallery.get("id"))
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    @staticmethod
    def _gallery_title(gallery: dict[str, Any]) -> str:
        title = gallery.get("title")
        if isinstance(title, dict):
            for key in ("pretty", "english", "japanese"):
                value = str(title.get(key) or "").strip()
                if value:
                    return value
        for key in ("pretty_title", "english_title", "japanese_title"):
            value = str(gallery.get(key) or "").strip()
            if value:
                return value
        return "untitled"

    @staticmethod
    def _upload_timestamp(gallery: dict[str, Any]) -> int | None:
        value = gallery.get("upload_date")
        if value is None:
            value = gallery.get("uploaded_at") or gallery.get("created_at")
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(float(value))
        except (TypeError, ValueError):
            pass
        try:
            return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None

    @staticmethod
    def _gallery_pages(gallery: dict[str, Any]) -> list[dict[str, Any]]:
        pages: Any = gallery.get("pages")
        images = gallery.get("images")
        if pages is None and isinstance(images, dict):
            pages = images.get("pages")
        if not isinstance(pages, list):
            raise ValueError("nhentai gallery has no pages array")
        return [page for page in pages if isinstance(page, dict)]

    @classmethod
    def _page_url(
        cls,
        page: dict[str, Any],
        *,
        media_id: str,
        page_number: int,
        image_server: str,
    ) -> str:
        for key in ("url", "image_url"):
            value = str(page.get(key) or "").strip()
            if value.startswith(("https://", "http://")):
                return value if cls._is_allowed_image_url(value) else ""

        path = str(page.get("path") or "").strip()
        if path:
            if path.startswith(("https://", "http://")):
                return path if cls._is_allowed_image_url(path) else ""
            if path.startswith("/"):
                return f"{image_server}{quote(path, safe='/._-')}"
            if path.startswith("galleries/"):
                return f"{image_server}/{quote(path, safe='/._-')}"
            return (
                f"{image_server}/galleries/{quote(media_id, safe='')}/"
                f"{quote(path, safe='._-')}"
            )

        extension = cls._page_extension(page)
        return (
            f"{image_server}/galleries/{quote(media_id, safe='')}/"
            f"{page_number}{extension}"
        )

    @staticmethod
    def _is_allowed_image_url(url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and (
            host == "nhentai.net" or host.endswith(".nhentai.net")
        )

    @staticmethod
    def _page_extension(page: dict[str, Any]) -> str:
        image_type = str(page.get("t") or page.get("type") or "").lower().strip()
        if image_type.startswith("."):
            image_type = image_type[1:]
        if image_type in _TYPE_EXTENSIONS:
            return _TYPE_EXTENSIONS[image_type]
        if image_type in ("avif", "gif", "jpeg", "jpg", "png", "webp"):
            return f".{image_type}"
        path = str(page.get("path") or "")
        suffix = PurePosixPath(urlparse(path).path).suffix.lower()
        return suffix if suffix in _KNOWN_EXTENSIONS else ".jpg"

    @staticmethod
    def _get_image_server(*, http_client: HttpClient, log: Any) -> str:
        fallback = "https://i.nhentai.net"
        try:
            payload = http_client.get_json("https://nhentai.net/api/v2/config")
            servers = payload.get("image_servers") or payload.get("imageServers") or []
            if isinstance(payload.get("result"), dict):
                result = payload["result"]
                servers = (
                    result.get("image_servers")
                    or result.get("imageServers")
                    or servers
                )
            if isinstance(servers, list) and servers:
                server = str(servers[0] or "").strip().rstrip("/")
                if server:
                    if not server.startswith(("https://", "http://")):
                        server = f"https://{server}"
                    if NhentaiGrabber._is_allowed_image_url(server):
                        return server
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            log.info(f"nhentai config failed, using fallback: {exc}")
        return fallback

    @staticmethod
    def _parse_tag(url: str) -> str:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host != "nhentai.net":
            raise ValueError(f"Unsupported nhentai host: {host or '(empty)'}")
        match = _TAG_RE.fullmatch(parsed.path or "")
        if not match:
            raise ValueError(f"Unsupported nhentai URL path: {parsed.path}")
        return match.group(1).lower()
