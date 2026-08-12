"""Destination path layout helpers for entry-point path modes."""

from __future__ import annotations

from pathlib import PurePosixPath

from app.models import (
    PATH_MODE_FLAT_BY_SCAN_DATE,
    PATH_MODE_NESTED,
    sanitize_path_part,
    validate_path_mode,
)


def build_dest_path(
    path_mode: str | None,
    *,
    nested_path: str,
    filename: str,
    scan_date: str,
    site: str = "",
    uniq_prefix: str = "",
) -> str:
    mode = validate_path_mode(path_mode or PATH_MODE_NESTED)
    safe_name = sanitize_path_part(filename, max_len=120)

    if mode == PATH_MODE_NESTED:
        return nested_path.replace("\\", "/")

    site_part = sanitize_path_part(site or "unknown-site", max_len=80)
    date_part = sanitize_path_part(scan_date or "unknown-date", max_len=32)
    prefix = sanitize_path_part(str(uniq_prefix or ""), max_len=40)
    if prefix:
        flat_name = f"{prefix}_{safe_name}"
    else:
        flat_name = safe_name

    # Avoid accidental absolute/relative escapes.
    flat_name = PurePosixPath(flat_name).name
    return f"{site_part}/{date_part}/{flat_name}"


def default_path_mode(entry_point: dict) -> str:
    return validate_path_mode(entry_point.get("path_mode") or PATH_MODE_NESTED)
