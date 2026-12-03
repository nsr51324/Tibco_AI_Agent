"""Read-only log search, date-range filtering, and incident window retrieval."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from config import MAX_LOG_RESULTS
from integrations.sources import get_active_log_dirs
from log_engine.parser import parse_log_file

ALLOWED_SUFFIXES = {".log", ".txt", ".out"}

# Lightweight in-memory cache keyed by (resolved_dir, file_signatures)
_CACHE: dict[str, Any] = {
    "signature": None,
    "records": [],
}


def _active_source_label() -> str:
    dirs = get_active_log_dirs()
    return ", ".join(str(d) for d, _ in dirs)


def _collect_log_files(extra_dirs: list[tuple[Path, set[str]]] | None = None) -> list[tuple[Path, float, int]]:
    targets: list[tuple[Path, set[str]]] = []
    for folder, suffixes in get_active_log_dirs():
        if folder.exists() and folder.is_dir():
            resolved = folder.resolve()
            if all(existing_dir != resolved for existing_dir, _ in targets):
                targets.append((resolved, suffixes or ALLOWED_SUFFIXES))
    if extra_dirs:
        for folder, suffixes in extra_dirs:
            if folder.exists() and folder.is_dir():
                resolved = folder.resolve()
                if all(existing_dir != resolved for existing_dir, _ in targets):
                    targets.append((resolved, suffixes or ALLOWED_SUFFIXES))

    seen_files: set[Path] = set()
    files: list[tuple[Path, float, int]] = []
    for folder, suffixes in targets:
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.suffix.lower() in suffixes:
                resolved_file = path.resolve()
                if resolved_file in seen_files:
                    continue
                seen_files.add(resolved_file)
                try:
                    stat = resolved_file.stat()
                    files.append((resolved_file, stat.st_mtime, stat.st_size))
                except OSError:
                    continue
    return files


def _all_logs(extra_dirs: list[tuple[Path, set[str]]] | None = None) -> list[dict[str, Any]]:
    files = _collect_log_files(extra_dirs=extra_dirs)
    signature = tuple((str(p), mtime, size) for p, mtime, size in files)

    if _CACHE["signature"] == signature:
        return _CACHE["records"]

    records: list[dict[str, Any]] = []
    for path, _, _ in files:
        records.extend(parse_log_file(path))
    records.sort(key=lambda item: item["_sort_timestamp"], reverse=True)

    _CACHE["signature"] = signature
    _CACHE["records"] = records
    return records


def clear_log_cache() -> None:
    """Clear the parsed log cache (useful when log sources change)."""
    _CACHE["signature"] = None
    _CACHE["records"] = []


def _public(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if not key.startswith("_")}


def _to_utc_epoch(dt: datetime) -> float:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).timestamp()
    return dt.astimezone(timezone.utc).timestamp()


def get_last_logs(limit: int = 10, server: str | None = None) -> dict[str, Any]:
    limit = max(1, min(int(limit), MAX_LOG_RESULTS))
    records = _all_logs()
    if server:
        records = [r for r in records if (r.get("server") or "").casefold() == server.casefold()]
    selected = records[:limit]
    return {
        "source": _active_source_label(),
        "requested": limit,
        "total_available": len(records),
        "returned": len(selected),
        "records": [_public(r) for r in selected],
        "note": "Only records found in the configured read-only log directory are returned.",
    }


def search_logs(
    query: str = "",
    limit: int = 20,
    severity: str | None = None,
    category: str | None = None,
    server: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), MAX_LOG_RESULTS))
    records = _all_logs()
    q = (query or "").casefold().strip()
    if q:
        records = [
            r
            for r in records
            if q in r["message"].casefold()
            or q in r["category"].casefold()
            or any(q in c.casefold() for c in r.get("categories", []))
            or q in (r.get("exception") or "").casefold()
            or q in (r.get("application") or "").casefold()
            or q in (r.get("server") or "").casefold()
        ]
    if severity:
        records = [r for r in records if r["severity"].casefold() == severity.casefold()]
    if category:
        cat_cf = category.casefold()
        records = [
            r
            for r in records
            if r["category"].casefold() == cat_cf
            or any(c.casefold() == cat_cf for c in r.get("categories", []))
        ]
    if server:
        records = [r for r in records if (r.get("server") or "").casefold() == server.casefold()]
    selected = records[:limit]
    return {
        "source": _active_source_label(),
        "query": query,
        "total_matched": len(records),
        "returned": len(selected),
        "records": [_public(r) for r in selected],
    }


def get_logs_by_date(
    start_date: str,
    end_date: str,
    limit: int = 100,
    server: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), MAX_LOG_RESULTS))
    try:
        start = datetime.fromisoformat(start_date.strip().replace("Z", "+00:00"))
        end = datetime.fromisoformat(end_date.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        return {"error": f"Invalid date. Use ISO format, e.g. 2026-11-04 or 2026-11-04T00:00:00. Details: {exc}"}

    # Date-only inputs mean the complete inclusive end date.
    if len(end_date.strip()) == 10:
        end = datetime.combine(end.date() + timedelta(days=1), time.min, tzinfo=end.tzinfo)

    start_epoch = _to_utc_epoch(start)
    end_epoch = _to_utc_epoch(end)
    if start_epoch > end_epoch:
        return {
            "error": f"Invalid date range: start_date ({start_date}) is after end_date ({end_date}).",
            "source": _active_source_label(),
        }

    records = _all_logs()
    if not records:
        return {
            "source": _active_source_label(),
            "start_date": start_date,
            "end_date": end_date,
            "order": "chronological",
            "total_available": 0,
            "matched": 0,
            "returned": 0,
            "records": [],
            "note": "No log records were loaded from the configured data source. Verify the log folder path in Settings.",
        }

    filtered = [
        record
        for record in records
        if record.get("_sort_timestamp", -1.0) >= 0 and start_epoch <= record["_sort_timestamp"] < end_epoch
    ]
    if server:
        srv_cf = server.casefold()
        filtered = [r for r in filtered if (r.get("server") or "").casefold() == srv_cf]
    if severity:
        sev_cf = severity.casefold()
        filtered = [r for r in filtered if (r.get("severity") or "").casefold() == sev_cf]
    if category:
        cat_cf = category.casefold()
        filtered = [
            r
            for r in filtered
            if (r.get("category") or "").casefold() == cat_cf
            or any(c.casefold() == cat_cf for c in r.get("categories", []))
        ]
    if query and query.strip():
        q_cf = query.strip().casefold()
        filtered = [
            r
            for r in filtered
            if q_cf in r["message"].casefold()
            or q_cf in r["category"].casefold()
            or any(q_cf in c.casefold() for c in r.get("categories", []))
            or q_cf in (r.get("exception") or "").casefold()
            or q_cf in (r.get("application") or "").casefold()
        ]
    # Return chronological order (oldest -> newest) for incident timeline reconstruction
    filtered.sort(key=lambda item: item["_sort_timestamp"])
    selected = filtered[:limit]
    return {
        "source": _active_source_label(),
        "start_date": start_date,
        "end_date": end_date,
        "order": "chronological",
        "total_available": len(records),
        "matched": len(filtered),
        "returned": len(selected),
        "records": [_public(r) for r in selected],
        "note": "No matching records means none were found in the configured log files; it does not prove the company never had such events.",
    }


def get_incident_window(
    center_time: str,
    minutes_before: int = 2,
    minutes_after: int = 2,
    limit: int = 100,
) -> dict:
    """Return logs in a symmetric window around a known incident timestamp.

    Args:
        center_time: ISO datetime string for the focal event, e.g. ``2026-11-25T14:31:00``.
        minutes_before: How many minutes before center_time to include (default 2).
        minutes_after: How many minutes after center_time to include (default 2).
        limit: Maximum number of records to return (default 100).

    Returns:
        A dict with the same keys as :func:`get_logs_by_date` plus
        ``center_time``, ``window_minutes_before``, and ``window_minutes_after``.
    """
    from datetime import timedelta  # noqa: PLC0415 (local to avoid circular)

    try:
        center = datetime.fromisoformat(center_time.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        return {"error": f"Invalid center_time: {exc}"}

    start = (center - timedelta(minutes=max(0, int(minutes_before)))).isoformat()
    end = (center + timedelta(minutes=max(0, int(minutes_after)))).isoformat()
    result = get_logs_by_date(start_date=start, end_date=end, limit=limit)
    result["center_time"] = center_time
    result["window_minutes_before"] = minutes_before
    result["window_minutes_after"] = minutes_after
    return result
