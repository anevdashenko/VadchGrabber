"""Entry point helpers, validation, and download keys."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4


_INVALID_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE = re.compile(r"\s+")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


PATH_MODE_NESTED = "nested"
PATH_MODE_FLAT_BY_SCAN_DATE = "flat_by_scan_date"
PATH_MODES = (PATH_MODE_NESTED, PATH_MODE_FLAT_BY_SCAN_DATE)


def create_entry_point(
    url: str,
    lookback_hours: int,
    *,
    path_mode: str = PATH_MODE_NESTED,
) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "url": url.strip(),
        "lookback_hours": lookback_hours,
        "path_mode": validate_path_mode(path_mode),
        "created_at": utc_now_iso(),
    }


def validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL is required")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must start with http:// or https://")

    return cleaned


def normalize_entry_url(url: str) -> str:
    """Validate and normalize supported entry URLs."""
    cleaned = validate_url(url)
    parsed = urlparse(cleaned)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host_bare = host[4:]
    else:
        host_bare = host

    if host_bare == "nhentai.net":
        match = re.fullmatch(
            r"/tag/([A-Za-z0-9][A-Za-z0-9_-]*)/?",
            parsed.path or "",
            flags=re.I,
        )
        if not match:
            raise ValueError(
                "nhentai URL must be a tag like https://nhentai.net/tag/group/"
            )
        return f"https://nhentai.net/tag/{match.group(1).lower()}/"

    is_reddit = (
        host_bare == "reddit.com"
        or host in {"old.reddit.com", "new.reddit.com", "www.reddit.com", "reddit.com"}
        or host_bare.endswith(".reddit.com")
    )
    if not is_reddit:
        return cleaned

    match = re.match(r"^/r/([A-Za-z0-9_]+)/?", parsed.path or "", flags=re.I)
    if not match:
        raise ValueError("Reddit URL must be a subreddit like https://reddit.com/r/name/")
    subreddit = match.group(1)
    return f"https://old.reddit.com/r/{subreddit}/"


def validate_lookback_hours(
    value: Any,
    *,
    min_hours: int,
    max_hours: int,
) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError("lookback_hours must be an integer")

    try:
        hours = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("lookback_hours must be an integer") from exc

    if hours < min_hours or hours > max_hours:
        raise ValueError(
            f"lookback_hours must be between {min_hours} and {max_hours}"
        )

    return hours


def validate_path_mode(value: Any) -> str:
    mode = str(value or PATH_MODE_NESTED).strip()
    if mode not in PATH_MODES:
        raise ValueError(
            f"path_mode must be one of: {', '.join(PATH_MODES)}"
        )
    return mode


def download_key(*, md5: str | None = None, source_url: str = "") -> str:
    if md5:
        return f"md5:{md5.lower()}"
    digest = hashlib.sha1(source_url.encode("utf-8")).hexdigest()
    return f"sha1:{digest}"


def sanitize_path_part(value: str, *, max_len: int = 80) -> str:
    text = (value or "").strip()
    text = _WHITESPACE.sub("_", text)
    text = _INVALID_PATH_CHARS.sub("_", text)
    text = text.strip(" ._")
    if not text:
        text = "untitled"
    return text[:max_len]


def guess_content_type(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".gif"):
        return "gif"
    if lower.endswith((".webm", ".mp4")):
        return "video"
    if lower.endswith((".avif", ".jpg", ".jpeg", ".png", ".webp")):
        return "image"
    return "unknown"
