"""Reddit grabber via old.reddit.com JSON listings."""

from __future__ import annotations

import json
import re
import threading
import time
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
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
from app.scan_log import NullScanLogger


_SUB_RE = re.compile(r"^/r/([A-Za-z0-9_]+)/?", re.I)
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{2,5}(?:$|\?)")
_REDGIFS_ID_RE = re.compile(
    r"redgifs\.com/(?:watch|ifr)/([A-Za-z0-9_-]+)",
    re.I,
)
_HTTP_URL_RE = re.compile(r"https?://[^\s<>'\"]+", re.I)


class _HrefParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        if tag.lower() != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                self.links.append(value)
                break


class RedditGrabber:
    name = "reddit"
    domains = (
        "reddit.com",
        "www.reddit.com",
        "old.reddit.com",
        "new.reddit.com",
    )

    _redgifs_token: str | None = None
    _redgifs_lock = threading.Lock()
    _links_file_lock = threading.Lock()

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
        log = config.get("scan_logger") or NullScanLogger()

        lookback_hours = int(entry_point["lookback_hours"])
        delay_ms = int(config["request_delay_ms"])
        extensions = list(config["media_extensions"])
        cutoff = int(time.time()) - lookback_hours * 3600

        subreddit = self._parse_subreddit(entry_point["url"])
        path_mode = default_path_mode(entry_point)
        scan_date = str(config.get("scan_date") or "")
        output_dir_value = config.get("resolved_output_dir")
        if output_dir_value is None:
            raise ValueError("resolved_output_dir is not configured")
        output_dir = Path(output_dir_value).resolve()
        after: str | None = None
        page = 0
        stop = False
        log.info(f"reddit scan begin r/{subreddit} lookback_h={lookback_hours}")

        while not stop:
            page += 1
            listing_url = self._listing_url(subreddit, after=after)
            jobs.update(
                job_id,
                message=f"Scanning r/{subreddit} page {page}",
            )
            log.info(f"reddit listing page={page} url={listing_url}")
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
                    output_dir=output_dir,
                    http_client=http_client,
                    log=log,
                )

            after = data.get("after")
            if stop or not after:
                break
            self._sleep(delay_ms)

        log.info(f"reddit scan end r/{subreddit}")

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
        output_dir: Path,
        http_client: HttpClient,
        log: Any,
    ) -> None:
        post_id = sanitize_path_part(str(post.get("id") or "unknown"), max_len=40)
        title = sanitize_path_part(str(post.get("title") or "untitled"))
        folder = f"{post_id}_{title}"
        permalink = str(post.get("permalink") or "")
        media_urls = self._extract_media_urls(post, http_client=http_client, log=log)
        log.info(
            f"reddit post id={post_id} title={post.get('title')!r} "
            f"domain={post.get('domain')} url={post.get('url')} "
            f"permalink={permalink} media_candidates={len(media_urls)}"
        )

        self._capture_comment_links(
            permalink=permalink,
            output_dir=output_dir,
            subreddit=subreddit,
            folder=folder,
            path_mode=path_mode,
            scan_date=scan_date,
            post_id=post_id,
            http_client=http_client,
            log=log,
        )

        seen: set[str] = set()
        index = 0
        queued = 0
        for source_url in media_urls:
            source_url = self._clean_url(source_url)
            if not source_url or source_url in seen:
                continue
            seen.add(source_url)

            filename = self._filename_for_url(source_url, index=index)
            if not is_media_filename(filename, extensions):
                lower = source_url.lower()
                if ".mp4" not in lower and not any(
                    lower.endswith(ext) for ext in extensions
                ):
                    log.info(f"reddit skip non-media url={source_url}")
                    continue
                if not filename.lower().endswith(tuple(extensions)):
                    if ".mp4" in lower:
                        filename = f"{post_id}_{index}.mp4"
                    else:
                        log.info(f"reddit skip unresolved ext url={source_url}")
                        continue

            index += 1
            nested_path = f"reddit.com/r/{subreddit}/{folder}/content/{filename}"
            dest_path = build_dest_path(
                path_mode,
                nested_path=nested_path,
                filename=filename,
                scan_date=scan_date,
                site="reddit.com",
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
            queued += 1
            log.info(f"reddit queue post={post_id} src={source_url} dest={dest_path}")

        if queued == 0:
            log.info(f"reddit post id={post_id} nothing queued")

    def _capture_comment_links(
        self,
        *,
        permalink: str,
        output_dir: Path,
        subreddit: str,
        folder: str,
        path_mode: str,
        scan_date: str,
        post_id: str,
        http_client: HttpClient,
        log: Any,
    ) -> None:
        if not permalink.startswith("/r/"):
            log.info(f"reddit comments skipped post={post_id} invalid permalink")
            return

        comments_url = (
            f"https://old.reddit.com{permalink.rstrip('/')}.json"
            "?raw_json=1&limit=500"
        )
        try:
            raw = http_client.request(comments_url)
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            links = self._extract_comment_links(payload)
        except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            log.info(f"reddit comments failed post={post_id} err={exc}")
            return

        try:
            links_path = self._links_file_path(
                output_dir=output_dir,
                subreddit=subreddit,
                folder=folder,
                path_mode=path_mode,
                scan_date=scan_date,
            )
            added = self._append_unique_links(links_path, links)
        except OSError as exc:
            log.info(f"reddit links write failed post={post_id} err={exc}")
            return

        log.info(
            f"reddit links post={post_id} found={len(links)} added={added} "
            f"path={links_path}"
        )

    @classmethod
    def _extract_comment_links(cls, payload: Any) -> list[str]:
        if not isinstance(payload, list) or len(payload) < 2:
            raise ValueError("Expected Reddit post and comments listings")

        comments_listing = payload[1]
        if not isinstance(comments_listing, dict):
            raise ValueError("Expected Reddit comments listing")

        children = ((comments_listing.get("data") or {}).get("children") or [])
        if not isinstance(children, list):
            raise ValueError("Expected Reddit comment children")

        links: list[str] = []
        seen: set[str] = set()
        stack = list(reversed(children))
        while stack:
            node = stack.pop()
            if not isinstance(node, dict) or node.get("kind") != "t1":
                continue
            data = node.get("data") or {}
            if not isinstance(data, dict):
                continue

            for link in cls._extract_links_from_text(
                body=str(data.get("body") or ""),
                body_html=str(data.get("body_html") or ""),
            ):
                if link not in seen:
                    seen.add(link)
                    links.append(link)

            replies = data.get("replies")
            if isinstance(replies, dict):
                reply_children = ((replies.get("data") or {}).get("children") or [])
                if isinstance(reply_children, list):
                    stack.extend(reversed(reply_children))

        return links

    @classmethod
    def _extract_links_from_text(cls, *, body: str, body_html: str) -> list[str]:
        candidates: list[str] = []
        if body_html:
            parser = _HrefParser()
            parser.feed(body_html)
            candidates.extend(parser.links)
        candidates.extend(match.group(0) for match in _HTTP_URL_RE.finditer(body))

        links: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            link = cls._normalize_comment_link(candidate)
            if link and link not in seen:
                seen.add(link)
                links.append(link)
        return links

    @staticmethod
    def _normalize_comment_link(url: str) -> str:
        link = unescape(str(url or "")).strip()
        link = link.rstrip(".,;:!?)]}'\"")
        if not link or any(char in link for char in "\r\n\t"):
            return ""
        parsed = urlparse(link)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        return link

    @staticmethod
    def _links_file_path(
        *,
        output_dir: Path,
        subreddit: str,
        folder: str,
        path_mode: str,
        scan_date: str,
    ) -> Path:
        output_root = output_dir.resolve()
        if path_mode == "nested":
            relative = (
                Path("reddit.com")
                / "r"
                / sanitize_path_part(subreddit, max_len=80)
                / sanitize_path_part(folder, max_len=180)
                / "links.txt"
            )
        else:
            relative = (
                Path("reddit.com")
                / sanitize_path_part(scan_date or "unknown-date", max_len=32)
                / "links.txt"
            )

        path = (output_root / relative).resolve()
        try:
            path.relative_to(output_root)
        except ValueError as exc:
            raise OSError("Reddit links path escapes output directory") from exc
        return path

    @classmethod
    def _append_unique_links(cls, path: Path, links: list[str]) -> int:
        if not links:
            return 0

        with cls._links_file_lock:
            existing_text = ""
            if path.exists():
                existing_text = path.read_text(encoding="utf-8")
            existing = {
                line.strip()
                for line in existing_text.splitlines()
                if line.strip()
            }
            new_links: list[str] = []
            known = set(existing)
            for link in links:
                if link not in known:
                    known.add(link)
                    new_links.append(link)
            if not new_links:
                return 0

            path.parent.mkdir(parents=True, exist_ok=True)
            prefix = ""
            if existing_text and not existing_text.endswith(("\n", "\r")):
                prefix = "\n"
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(prefix + "\n".join(new_links) + "\n")
            return len(new_links)

    def _extract_media_urls(
        self,
        post: dict[str, Any],
        *,
        http_client: HttpClient,
        log: Any,
    ) -> list[str]:
        animated: list[str] = []
        static: list[str] = []

        # Native reddit video
        for block_name in ("media", "secure_media"):
            block = post.get(block_name) or {}
            reddit_video = block.get("reddit_video") or {}
            if reddit_video.get("fallback_url"):
                animated.append(str(reddit_video["fallback_url"]))

        # Gallery / media_metadata — prefer mp4/gif over still
        metadata = post.get("media_metadata") or {}
        if isinstance(metadata, dict):
            for item in metadata.values():
                if not isinstance(item, dict):
                    continue
                if item.get("status") and item.get("status") != "valid":
                    continue
                source = item.get("s") or {}
                picked = None
                for key in ("mp4", "gif", "u"):
                    if source.get(key):
                        picked = str(source[key])
                        break
                if not picked:
                    continue
                if picked.lower().endswith((".mp4", ".gif")) or "mp4" in picked.lower():
                    animated.append(picked)
                else:
                    static.append(picked)

        # Preview: prefer animated variants over still frame
        preview = post.get("preview") or {}
        images = preview.get("images") or []
        for image in images:
            if not isinstance(image, dict):
                continue
            variants = image.get("variants") or {}
            got_animated = False
            for variant_name in ("mp4", "gif"):
                variant = variants.get(variant_name) or {}
                variant_source = variant.get("source") or {}
                if variant_source.get("url"):
                    animated.append(str(variant_source["url"]))
                    got_animated = True
            if not got_animated:
                source = image.get("source") or {}
                if source.get("url"):
                    static.append(str(source["url"]))

        # Direct / embed hosts
        url = str(post.get("url_overridden_by_dest") or post.get("url") or "")
        if url:
            host = urlparse(url).netloc.lower()
            if "redgifs.com" in host:
                resolved = self._resolve_redgifs(url, http_client=http_client, log=log)
                animated.extend(resolved)
            elif url.lower().endswith(".gifv"):
                animated.append(url[:-5] + ".mp4")
            else:
                # i.redd.it / imgur direct etc.
                lower = url.lower()
                if any(lower.endswith(ext) for ext in (".mp4", ".webm", ".gif")):
                    animated.append(url)
                else:
                    static.append(url)

        # If we already have real video/gif, skip still posters/previews.
        if animated:
            return animated
        return static

    def _resolve_redgifs(
        self,
        url: str,
        *,
        http_client: HttpClient,
        log: Any,
    ) -> list[str]:
        match = _REDGIFS_ID_RE.search(url)
        if not match:
            log.info(f"redgifs unresolved id from url={url}")
            return []
        gif_id = match.group(1)
        try:
            token = self._get_redgifs_token(http_client)
            data = http_client.get_json(
                f"https://api.redgifs.com/v2/gifs/{gif_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            gif = data.get("gif") or {}
            urls = gif.get("urls") or {}
            for key in ("hd", "sd", "gif"):
                if urls.get(key):
                    media_url = str(urls[key])
                    log.info(f"redgifs resolved id={gif_id} via={key} url={media_url}")
                    return [media_url]
            log.info(f"redgifs no media urls id={gif_id}")
        except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            log.info(f"redgifs resolve failed id={gif_id} err={exc}")
            # Reset token on auth-ish failures.
            with self._redgifs_lock:
                type(self)._redgifs_token = None
        return []

    def _get_redgifs_token(self, http_client: HttpClient) -> str:
        with self._redgifs_lock:
            if type(self)._redgifs_token:
                return type(self)._redgifs_token
            payload = http_client.get_json("https://api.redgifs.com/v2/auth/temporary")
            token = str(payload.get("token") or "")
            if not token:
                raise ValueError("RedGIFs token missing")
            type(self)._redgifs_token = token
            return token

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
        return text

    @staticmethod
    def _filename_for_url(url: str, *, index: int) -> str:
        parsed = urlparse(url)
        name = unquote(parsed.path.rsplit("/", 1)[-1] or "")
        if not name or name in (".", ".."):
            name = f"media_{index}"
        if "?" in name:
            name = name.split("?", 1)[0]
        if not _EXT_RE.search(name):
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
