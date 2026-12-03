"""Read-only log file parser handling multiline stack traces, metadata, and redaction."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from log_engine.classifier import classify_all_errors
from log_engine.redaction import redact_sensitive_data

TIMESTAMP_RE = re.compile(
    r"(?P<ts>(?:\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?(?:Z|[+-]\d{2}:?\d{2})?)|"
    r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?)"
)
SEVERITY_RE = re.compile(r"\b(?P<severity>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|CRITICAL)\b", re.I)
EXCEPTION_RE = re.compile(r"\b(?:[a-zA-Z_$][\w$]*\.)*[A-Z][A-Za-z0-9_$]*(?:Exception|Error)\b")
KV_RE = re.compile(r"\b(server|host|application|app|engine|component)\s*[=:]\s*([^\s,;]+)", re.I)
SERVER_FILENAME_RE = re.compile(r"\b([A-Z]{2,8}\d{2,4})\b")


def _parse_timestamp(value: str) -> datetime | None:
    clean = value.strip().replace(",", ".").replace("/", "-")
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    # Normalize +HHMM to +HH:MM for Python 3.10 fromisoformat compatibility
    tz_no_colon = re.search(r"([+-]\d{2})(\d{2})$", clean)
    if tz_no_colon:
        clean = clean[: tz_no_colon.start()] + f"{tz_no_colon.group(1)}:{tz_no_colon.group(2)}"
    try:
        return datetime.fromisoformat(clean)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(clean, fmt)
        except ValueError:
            continue
    return None


def _to_utc_epoch(dt: datetime) -> float:
    """Convert both naive and aware datetimes consistently to UTC epoch seconds."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).timestamp()
    return dt.astimezone(timezone.utc).timestamp()


def _metadata(text: str, filename: str = "") -> dict[str, str | None]:
    found: dict[str, str | None] = {
        "server": None,
        "application": None,
        "engine": None,
        "component": None,
    }
    for match in KV_RE.finditer(text):
        key = match.group(1).lower()
        normalized = {"host": "server", "app": "application"}.get(key, key)
        if normalized in found and found[normalized] is None:
            found[normalized] = match.group(2).strip()

    if found["server"] is None and filename:
        fn_match = SERVER_FILENAME_RE.search(filename)
        if fn_match:
            found["server"] = fn_match.group(1).upper()

    if found["component"] is None:
        lower = text.lower()
        if "[ems" in lower:
            found["component"] = "EMS"
        elif "tibco hawk" in lower:
            found["component"] = "HAWK"

    return found


def _split_events(lines: list[str]) -> list[tuple[int, str]]:
    """Group multiline Java stack traces and continuation lines with their timestamped event."""
    events: list[tuple[int, str]] = []
    current: list[str] = []
    start_line = 1
    for line_number, line in enumerate(lines, start=1):
        if TIMESTAMP_RE.search(line):
            if current:
                events.append((start_line, "\n".join(current)))
            current = [line]
            start_line = line_number
        elif current:
            current.append(line)
        elif line.strip():
            current = [line]
            start_line = line_number
    if current:
        events.append((start_line, "\n".join(current)))
    return events


def parse_log_file(path: Path) -> list[dict[str, Any]]:
    """Parse a single log file into structured, redacted event dictionaries."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    output: list[dict[str, Any]] = []
    for line_number, event_text in _split_events(raw.splitlines()):
        ts_match = TIMESTAMP_RE.search(event_text)
        timestamp_text = ts_match.group("ts") if ts_match else None
        parsed_ts = _parse_timestamp(timestamp_text) if timestamp_text else None

        sev_match = SEVERITY_RE.search(event_text)
        severity = sev_match.group("severity").upper() if sev_match else "UNKNOWN"
        if severity == "WARNING":
            severity = "WARN"

        exception_match = EXCEPTION_RE.search(event_text)
        metadata = _metadata(event_text, path.name)
        categories = classify_all_errors(event_text)
        sanitized = redact_sensitive_data(event_text)

        signature_source = re.sub(r"\d+", "#", event_text[:500]).lower()
        event_id = hashlib.sha1(
            f"{path.name}:{line_number}:{signature_source}".encode("utf-8", errors="ignore")
        ).hexdigest()[:12]

        output.append(
            {
                "event_id": event_id,
                "timestamp": parsed_ts.isoformat() if parsed_ts else (timestamp_text or "UNKNOWN"),
                "_sort_timestamp": _to_utc_epoch(parsed_ts) if parsed_ts else -1.0,
                "line_number": line_number,
                "severity": severity,
                "category": categories[0],
                "categories": categories,
                "exception": exception_match.group(0) if exception_match else None,
                "source_file": path.name,
                "server": metadata["server"],
                "application": metadata["application"],
                "engine": metadata["engine"],
                "component": metadata["component"],
                "message": sanitized[:5000],
            }
        )
    return output
