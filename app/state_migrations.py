"""State schema versioning and sequential migrations."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable

from app.models import PATH_MODE_NESTED, validate_path_mode


CURRENT_STATE_VERSION = 1

MigrateFn = Callable[[dict[str, Any]], dict[str, Any]]


def empty_state(version: int = CURRENT_STATE_VERSION) -> dict[str, Any]:
    return {
        "version": int(version),
        "entry_points": [],
        "downloads": {},
        "jobs": {},
    }


def detect_state_version(data: dict[str, Any]) -> int:
    if "version" not in data:
        # Legacy unversioned state.json written before schema versioning.
        return 0
    value = data.get("version")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("state version must be an integer")
    if value < 0:
        raise ValueError("state version must be >= 0")
    return value


def migrate_v0_to_v1(data: dict[str, Any]) -> dict[str, Any]:
    """Legacy unversioned state -> v1 with explicit version and defaults."""
    migrated = empty_state(1)
    entry_points = data.get("entry_points")
    downloads = data.get("downloads")
    jobs = data.get("jobs")

    if isinstance(entry_points, list):
        normalized_entries: list[dict[str, Any]] = []
        for item in entry_points:
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            if "path_mode" not in entry:
                entry["path_mode"] = PATH_MODE_NESTED
            else:
                try:
                    entry["path_mode"] = validate_path_mode(entry.get("path_mode"))
                except ValueError:
                    entry["path_mode"] = PATH_MODE_NESTED
            normalized_entries.append(entry)
        migrated["entry_points"] = normalized_entries

    if isinstance(downloads, dict):
        migrated["downloads"] = {
            str(key): dict(value)
            for key, value in downloads.items()
            if isinstance(value, dict)
        }

    if isinstance(jobs, dict):
        migrated["jobs"] = {
            str(key): dict(value)
            for key, value in jobs.items()
            if isinstance(value, dict)
        }

    return migrated


# from_version -> migrator that returns state at from_version + 1
MIGRATIONS: dict[int, MigrateFn] = {
    0: migrate_v0_to_v1,
}


def migrate_state(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Bring state up to CURRENT_STATE_VERSION.

    Returns (state, changed). Raises if state is newer than this code supports
    or if a migration step is missing.
    """
    if not isinstance(data, dict):
        raise ValueError("state.json must contain a JSON object")

    version = detect_state_version(data)
    if version > CURRENT_STATE_VERSION:
        raise ValueError(
            f"state.json version {version} is newer than supported "
            f"{CURRENT_STATE_VERSION}; upgrade the app or restore a backup"
        )

    current = deepcopy(data)
    changed = False
    while version < CURRENT_STATE_VERSION:
        migrator = MIGRATIONS.get(version)
        if migrator is None:
            raise ValueError(f"No migration registered from state version {version}")
        current = migrator(current)
        next_version = detect_state_version(current)
        if next_version != version + 1:
            raise ValueError(
                f"Migration from {version} must produce version {version + 1}, "
                f"got {next_version}"
            )
        version = next_version
        changed = True

    # Keep shape stable even when already current.
    normalized = empty_state(CURRENT_STATE_VERSION)
    normalized["entry_points"] = list(current.get("entry_points") or [])
    normalized["downloads"] = dict(current.get("downloads") or {})
    normalized["jobs"] = dict(current.get("jobs") or {})
    if (
        not changed
        and (
            current.get("version") != CURRENT_STATE_VERSION
            or set(current.keys()) != set(normalized.keys())
        )
    ):
        changed = True
    return normalized, changed
