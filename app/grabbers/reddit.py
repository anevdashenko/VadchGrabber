"""Reddit grabber via old.reddit.com JSON listings."""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlparse, urlencode
from uuid import uuid4

from app.download_manager import DownloadItem, DownloadManager
from app.grabbers.base import is_media_filename
from app.http_client import HttpClient
from app.jobs import JobStore
from app.models import download_key, guess_content_type, sanitize_path_part
from app.path_layout import build_dest_path, default_path_mode


_SUB_RE = re.compile(r"^/r/([A-Za-z0-9_]+)/?", re.I)
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{2,5}(?:$|\?)")


class RedditGrabber:
    name = "reddit"
    domains = (
        "reddit.com",
        "www.reddit.com",
        "old.reddit.com",
        "new.reddit.com",
    )

    def supports(self, url: str) -> bool:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        return host == "reddit.com" or host.endswith(".reddit.com")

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

        lookback_hours = int(entry_point["lookback_hours"])
        delay_ms = int(config["request_delay_ms"])
        extensions = list(config["media_extensions"])
        cutoff = int(time.time()) - lookback_hours * 3600

        subreddit = self._parse_subreddit(entry_point["url"])
        path_mode = default_path_mode(entry_point)
        scan_date = str(config.get("scan_date") or "")
        after: str | None = None
        page = 0
        stop = False

        while not stop:
            page += 1
            listing_url = self._listing_url(subreddit, after=after)
            jobs.update(
                job_id,
                message=f"Scanning r/{subreddit} page {page}",
            )
            try:
                payload = http_client.get_json(listing_url)
            except (HTTPError, URLError, TimeoutError, ValueError) as exc:
                raise ValueError(f"Reddit listing failed: {exc}") from exc

            data = payload.get("data") or {}
            children = data.get("children") or []
            if not children:
                break

            for child in children:
                post = (child or {}).get("data") or {}
                created = int(post.get("created_utc") or 0)
                if created < cutoff:
                    stop = True
                    break

                self._enqueue_post_media(
                    post=post,
                    subreddit=subreddit,
                    entry_point=entry_point,
                    job_id=job_id,
                    download_manager=download_manager,
                    jobs=jobs,
                    extensions=extensions,
                    path_mode=path_mode,
                    scan_date=scan_date,
                )

            after = data.get("after")
            if stop or not after:
                break
            self._sleep(delay_ms)

    def _enqueue_post_media(
        self,
        *,
        post: dict[str, Any],
        subreddit: str,
        entry_point: dict[str, Any],
        job_id: str,
        download_manager: DownloadManager,
        jobs: JobStore,
        extensions: list[str],
        path_mode: str,
        scan_date: str,
    ) -> None:
        post_id = str(post.get("id") or "unknown")
        title = sanitize_path_part(str(post.get("title") or "untitled"))
        folder = f"{post_id}_{title}"
        media_urls = self._extract_media_urls(post)

        seen: set[str] = set()
        index = 0
        for source_url in media_urls:
            source_url = self._clean_url(source_url)
            if not source_url or source_url in seen:
                continue
            seen.add(source_url)

            filename = self._filename_for_url(source_url, index=index)
            if not is_media_filename(filename, extensions):
                # Allow reddit video fallback even if query string obscures extension.
                if ".mp4" not in source_url.lower() and not any(
                    source_url.lower().endswith(ext) for ext in extensions
                ):
                    continue
                if not filename.lower().endswith(tuple(extensions)):
                    if ".mp4" in source_url.lower():
                        filename = f"{post_id}_{index}.mp4"
                    else:
                        continue

            index += 1
            nested_path = f"reddit.com/r/{subreddit}/{folder}/content/{filename}"
            dest_path = build_dest_path(
                path_mode,
                nested_path=nested_path,
                filename=filename,
                scan_date=scan_date,
                uniq_prefix=post_id,
            )
            key = download_key(source_url=source_url)
            item = DownloadItem(
                id=str(uuid4()),
                entry_point_id=entry_point["id"],
                job_id=job_id,
                source_url=source_url,
                dest_path=dest_path,
                site="reddit.com",
                thread_key=f"r/{subreddit}/{post_id}",
                filename=filename,
                content_type=guess_content_type(filename),
                meta={
                    "subreddit": subreddit,
                    "post_id": post_id,
                    "title": post.get("title"),
                },
                key=key,
            )
            jobs.bump(job_id, found=1)
            download_manager.enqueue(item)

    def _extract_media_urls(self, post: dict[str, Any]) -> list[str]:
        urls: list[str] = []

        # Native reddit video
        media = post.get("media") or {}
        reddit_video = media.get("reddit_video") or {}
        if reddit_video.get("fallback_url"):
            urls.append(str(reddit_video["fallback_url"]))

        secure_media = post.get("secure_media") or {}
        secure_video = secure_media.get("reddit_video") or {}
        if secure_video.get("fallback_url"):
            urls.append(str(secure_video["fallback_url"]))

        # Gallery
        metadata = post.get("media_metadata") or {}
        if isinstance(metadata, dict):
            for item in metadata.values():
                if not isinstance(item, dict):
                    continue
                if item.get("status") and item.get("status") != "valid":
                    continue
                source = item.get("s") or {}
                for key in ("u", "gif", "mp4"):
                    if source.get(key):
                        urls.append(str(source[key]))
                        break

        # Preview images / gif mp4
        preview = post.get("preview") or {}
        images = preview.get("images") or []
        for image in images:
            if not isinstance(image, dict):
                continue
            source = image.get("source") or {}
            if source.get("url"):
                urls.append(str(source["url"]))
            variants = image.get("variants") or {}
            for variant_name in ("gif", "mp4"):
                variant = variants.get(variant_name) or {}
                variant_source = variant.get("source") or {}
                if variant_source.get("url"):
                    urls.append(str(variant_source["url"]))

        # Direct url (i.redd.it, imgur, etc.)
        url = str(post.get("url_overridden_by_dest") or post.get("url") or "")
        if url:
            urls.append(url)

        return urls

    def _listing_url(self, subreddit: str, *, after: str | None) -> str:
        query = {"limit": "100", "raw_json": "1"}
        if after:
            query["after"] = after
        return f"https://old.reddit.com/r/{subreddit}/new/.json?{urlencode(query)}"

    def _parse_subreddit(self, url: str) -> str:
        parsed = urlparse(url)
        match = _SUB_RE.match(parsed.path or "")
        if not match:
            raise ValueError(f"Unsupported Reddit URL path: {parsed.path}")
        return match.group(1)

    @staticmethod
    def _clean_url(url: str) -> str:
        text = unquote(str(url or "")).replace("&amp;", "&").strip()
        if not text:
            return ""
        # preview.redd.it sometimes needs raw decode already handled
        return text

    @staticmethod
    def _filename_for_url(url: str, *, index: int) -> str:
        parsed = urlparse(url)
        name = unquote(parsed.path.rsplit("/", 1)[-1] or "")
        if not name or name in (".", ".."):
            name = f"media_{index}"
        # Strip query-looking leftovers
        if "?" in name:
            name = name.split("?", 1)[0]
        if not _EXT_RE.search(name):
            # Infer from URL
            lower = url.lower()
            if ".mp4" in lower:
                name = f"{name}.mp4"
            elif ".gif" in lower:
                name = f"{name}.gif"
            elif ".png" in lower:
                name = f"{name}.png"
            elif ".webp" in lower:
                name = f"{name}.webp"
            elif ".jpeg" in lower or ".jpg" in lower:
                name = f"{name}.jpg"
        return sanitize_path_part(name, max_len=120)

    @staticmethod
    def _sleep(delay_ms: int) -> None:
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
