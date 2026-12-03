"""Read-only log data source registry and directory connectivity verification."""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from config import LOG_DIR, SOURCES_FILE


class LogDataSource(BaseModel):
    source_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    source_name: str = Field(min_length=1, max_length=120)
    source_type: str = Field(default="bw5_logs", description="bw5_logs, ems_logs, hawk_logs, linux_logs, tra_logs, or other")
    server_name: str = Field(default="UNKNOWN")
    environment: str = Field(default="DEMO")
    application: str = Field(default="ALL")
    log_folder_path: str = Field(min_length=1)
    file_extensions: list[str] = Field(default_factory=lambda: [".log", ".txt", ".out"])
    enabled: bool = True
    read_only: bool = True


def _default_sources() -> list[dict[str, Any]]:
    """Build default log sources from AppConfig, falling back to hardcoded demo values."""
    try:
        from config import get_app_config  # noqa: PLC0415
        cfg = get_app_config()
        if cfg.log_sources:
            sources = []
            for src in cfg.log_sources:
                if not isinstance(src, dict):
                    continue
                sources.append(
                    LogDataSource(
                        source_id=src.get("source_id", "config-default"),
                        source_name=src.get("name", "Configured Log Source"),
                        source_type=src.get("type", "bw5_logs"),
                        server_name=src.get("server_name", "UNKNOWN"),
                        environment=cfg.environment,
                        application=src.get("application", "ALL"),
                        log_folder_path=str(src.get("path", str(LOG_DIR))),
                        file_extensions=src.get("extensions", [".log", ".txt", ".out"]),
                        enabled=src.get("enabled", True),
                        read_only=True,
                    ).model_dump()
                )
            if sources:
                return sources
    except Exception:  # noqa: BLE001
        pass
    # Fallback: safe demo default (no hardcoded company names)
    return [
        LogDataSource(
            source_id="sample-default",
            source_name="Sample Demo Logs",
            source_type="bw5_logs",
            server_name="UNKNOWN",
            environment="DEMO",
            application="ALL",
            log_folder_path=str(LOG_DIR),
            file_extensions=[".log", ".txt", ".out"],
            enabled=True,
            read_only=True,
        ).model_dump()
    ]


def load_sources() -> list[dict[str, Any]]:
    """Load configured log data sources from disk, initializing defaults if absent."""
    if not SOURCES_FILE.exists():
        SOURCES_FILE.parent.mkdir(parents=True, exist_ok=True)
        defaults = _default_sources()
        SOURCES_FILE.write_text(json.dumps(defaults, indent=2), encoding="utf-8")
        return defaults
    try:
        data = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return _default_sources()


def save_sources(sources: list[dict[str, Any]]) -> None:
    SOURCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    SOURCES_FILE.write_text(json.dumps(sources, indent=2), encoding="utf-8")


def get_active_log_dirs() -> list[tuple[Path, set[str]]]:
    """Return enabled log directories and their allowed extensions."""
    dirs: list[tuple[Path, set[str]]] = []
    for src in load_sources():
        if not src.get("enabled", True):
            continue
        folder_str = (src.get("log_folder_path") or "").strip()
        if not folder_str:
            continue
        exts = {
            ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            for ext in src.get("file_extensions", [".log", ".txt", ".out"])
        }
        dirs.append((Path(folder_str).expanduser(), exts or {".log", ".txt", ".out"}))
    if not dirs:
        dirs.append((LOG_DIR.expanduser(), {".log", ".txt", ".out"}))
    return dirs


def get_active_source_summary() -> str:
    """Return a concise label describing currently enabled log sources."""
    enabled = [s for s in load_sources() if s.get("enabled", True)]
    if not enabled:
        return str(LOG_DIR)
    if len(enabled) == 1:
        s = enabled[0]
        return f"{s.get('source_name')} ({s.get('environment', 'DEMO')})"
    return f"{len(enabled)} active sources"


def add_or_update_source(source: LogDataSource) -> dict[str, Any]:
    sources = load_sources()
    payload = source.model_dump()
    for idx, existing in enumerate(sources):
        if existing.get("source_id") == payload["source_id"] or existing.get("source_name") == payload["source_name"]:
            sources[idx] = payload
            save_sources(sources)
            return payload
    sources.append(payload)
    save_sources(sources)
    return payload


def test_source_connection(source_id: str | None = None, log_folder_path: str | None = None, file_extensions: list[str] | None = None) -> dict[str, Any]:
    """Verify that a configured log folder exists and is readable without modifying any files."""
    target_path_str = log_folder_path
    extensions = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in (file_extensions or [".log", ".txt", ".out"])}
    source_name = "custom_path"

    if source_id:
        match = next((s for s in load_sources() if s.get("source_id") == source_id), None)
        if not match:
            return {"status": "not_found", "connected": False, "message": f"Data source '{source_id}' was not found."}
        source_name = match.get("source_name", source_id)
        target_path_str = match.get("log_folder_path")
        extensions = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in match.get("file_extensions", [".log", ".txt", ".out"])}

    if not target_path_str:
        return {"status": "invalid", "connected": False, "message": "No log_folder_path provided."}

    folder = Path(target_path_str).expanduser()
    if not folder.exists():
        return {
            "status": "unreachable",
            "connected": False,
            "source_name": source_name,
            "path": str(folder),
            "message": "Log folder path does not exist.",
        }
    if not folder.is_dir():
        return {
            "status": "invalid",
            "connected": False,
            "source_name": source_name,
            "path": str(folder),
            "message": "Configured path is not a directory.",
        }

    try:
        matching_files = [
            p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in extensions
        ]
        # Verify read-only access on first file if present
        if matching_files:
            with matching_files[0].open("r", encoding="utf-8", errors="replace") as fh:
                fh.read(128)
        return {
            "status": "ok",
            "connected": True,
            "read_only": True,
            "source_name": source_name,
            "path": str(folder.resolve()),
            "matching_files_count": len(matching_files),
            "sample_files": [p.name for p in matching_files[:10]],
        }
    except OSError as exc:
        return {
            "status": "permission_or_io_error",
            "connected": False,
            "source_name": source_name,
            "path": str(folder),
            "message": f"Cannot read log directory: {exc}",
        }
