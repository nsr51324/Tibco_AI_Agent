"""Typed application configuration loader backed by config/config.yaml and .env."""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

logger = logging.getLogger("tibco_ai_agent.config")

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"
CONFIG_YAML_PATH = BASE_DIR / "config" / "config.yaml"

load_dotenv(dotenv_path=ENV_FILE, override=True)


class AppConfig(BaseModel):
    """Typed application configuration loaded from config/config.yaml with env fallbacks."""

    company_name: str = "Demo Company A"
    environment: str = "DEMO"
    timezone: str = "UTC"
    log_sources: list[dict[str, Any]] = Field(default_factory=list)
    redaction_rules: list[dict[str, Any]] = Field(default_factory=list)
    classification_map: dict[str, Any] = Field(default_factory=dict)
    llm: dict[str, Any] = Field(default_factory=dict)
    limits: dict[str, Any] = Field(default_factory=dict)
    runbooks_path: str = "data/runbooks"
    audit_log_path: str = "logs/audit.jsonl"


_CONFIG_LOCK = threading.Lock()
_CACHED_CONFIG: AppConfig | None = None
_CACHED_MTIME: float | None = None
_CACHED_PATH: Path | None = None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        logger.warning("Invalid integer for env var %s=%r; using default %d.", name, raw, default)
        return default


def _default_llm_config() -> dict[str, Any]:
    return {
        "provider": os.getenv("LLM_PROVIDER", "gemini").strip() or "gemini",
        "model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash",
        "api_key_env": "GEMINI_API_KEY",
        "timeout_ms": _env_int("LLM_TIMEOUT_MS", 60000),
        "max_output_tokens": _env_int("LLM_MAX_OUTPUT_TOKENS", 8192),
        "thinking_budget": _env_int("LLM_THINKING_BUDGET", 0),
        "max_retries": _env_int("LLM_MAX_RETRIES", 2),
        "backoff_seconds": [2, 4],
    }


def _default_limits_config() -> dict[str, Any]:
    return {
        "max_log_results": _env_int("MAX_LOG_RESULTS", 100),
        "max_tool_rounds": _env_int("MAX_TOOL_ROUNDS", 5),
        "demo_fallback_on_error": _env_bool("DEMO_FALLBACK_ON_LLM_ERROR", True),
    }


def _default_log_sources() -> list[dict[str, Any]]:
    log_dir = os.getenv("LOG_DIR", str(BASE_DIR / "data" / "sample_logs")).strip()
    return [
        {
            "name": "Configured Log Directory",
            "type": "file",
            "path": log_dir or str(BASE_DIR / "data" / "sample_logs"),
            "enabled": True,
            "extensions": [".log", ".txt", ".out"],
        }
    ]


def _build_env_fallback_config() -> AppConfig:
    """Build AppConfig purely from environment variables and built-in defaults."""
    knowledge_dir = os.getenv("KNOWLEDGE_DIR", str(BASE_DIR / "data" / "runbooks")).strip()
    runbooks_path = os.getenv("RUNBOOKS_PATH", knowledge_dir).strip() or knowledge_dir
    return AppConfig(
        company_name=os.getenv("COMPANY_NAME", "TIBCO AI Log Assistant").strip() or "TIBCO AI Log Assistant",
        environment=os.getenv("ENVIRONMENT", "DEMO").strip() or "DEMO",
        timezone=os.getenv("TIMEZONE", "UTC").strip() or "UTC",
        log_sources=_default_log_sources(),
        redaction_rules=[],
        classification_map={},
        llm=_default_llm_config(),
        limits=_default_limits_config(),
        runbooks_path=runbooks_path,
        audit_log_path=os.getenv("AUDIT_LOG_PATH", "logs/audit.jsonl").strip() or "logs/audit.jsonl",
    )


def load_yaml_config(config_path: Path | str | None = None) -> dict[str, Any] | None:
    """Load YAML config safely, returning None on FileNotFoundError or yaml.YAMLError."""
    path = Path(config_path) if config_path is not None else CONFIG_YAML_PATH
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except FileNotFoundError:
        logger.info("Config file not found at %s; using environment variable fallbacks.", path)
        return None
    except yaml.YAMLError as exc:
        logger.warning("Failed to parse YAML config at %s (%s); using environment variable fallbacks.", path, exc)
        return None
    except OSError as exc:
        logger.warning("Unable to read config file at %s (%s); using environment variable fallbacks.", path, exc)
        return None

    if not isinstance(data, dict):
        logger.warning("YAML config at %s did not produce a mapping; using environment variable fallbacks.", path)
        return None
    return data


def _build_app_config(raw: dict[str, Any] | None) -> AppConfig:
    fallback = _build_env_fallback_config()
    if raw is None:
        return fallback

    llm_cfg = dict(fallback.llm)
    if isinstance(raw.get("llm"), dict):
        llm_cfg.update(raw["llm"])

    limits_cfg = dict(fallback.limits)
    if isinstance(raw.get("limits"), dict):
        limits_cfg.update(raw["limits"])

    raw_sources = raw.get("log_sources")
    log_sources = raw_sources if isinstance(raw_sources, list) else fallback.log_sources

    raw_redaction = raw.get("redaction_rules")
    redaction_rules = raw_redaction if isinstance(raw_redaction, list) else []

    raw_classification = raw.get("classification_map")
    classification_map = raw_classification if isinstance(raw_classification, dict) else {}

    return AppConfig(
        company_name=str(raw.get("company_name") or fallback.company_name),
        environment=str(raw.get("environment") or fallback.environment),
        timezone=str(raw.get("timezone") or fallback.timezone),
        log_sources=log_sources,
        redaction_rules=redaction_rules,
        classification_map=classification_map,
        llm=llm_cfg,
        limits=limits_cfg,
        runbooks_path=str(raw.get("runbooks_path") or fallback.runbooks_path),
        audit_log_path=str(raw.get("audit_log_path") or fallback.audit_log_path),
    )


def _get_file_mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except (FileNotFoundError, OSError):
        return None


def get_app_config(config_path: Path | str | None = None) -> AppConfig:
    """Return cached AppConfig singleton, reloading automatically if config.yaml mtime changes."""
    global _CACHED_CONFIG, _CACHED_MTIME, _CACHED_PATH

    target_path = (Path(config_path) if config_path is not None else CONFIG_YAML_PATH).resolve()
    with _CONFIG_LOCK:
        current_mtime = _get_file_mtime(target_path)
        if _CACHED_CONFIG is not None and _CACHED_PATH == target_path and _CACHED_MTIME == current_mtime:
            return _CACHED_CONFIG

        raw = load_yaml_config(target_path)
        config_obj = _build_app_config(raw)
        _CACHED_CONFIG = config_obj
        _CACHED_MTIME = current_mtime
        _CACHED_PATH = target_path
        return config_obj


def clear_config_cache() -> None:
    """Reset the cached AppConfig singleton."""
    global _CACHED_CONFIG, _CACHED_MTIME, _CACHED_PATH
    with _CONFIG_LOCK:
        _CACHED_CONFIG = None
        _CACHED_MTIME = None
        _CACHED_PATH = None


def get_gemini_api_key() -> str:
    """Reload .env if present and return the latest configured Gemini API key."""
    load_dotenv(dotenv_path=ENV_FILE, override=True)
    cfg = get_app_config()
    api_key_env = str(cfg.llm.get("api_key_env") or "GEMINI_API_KEY").strip()
    return os.getenv(api_key_env, "").strip()


def effective_model_name() -> str:
    """Return the configured Gemini model name (YAML primary, GEMINI_MODEL env fallback)."""
    if _get_file_mtime(CONFIG_YAML_PATH) is not None:
        cfg = get_app_config()
        yaml_model = str(cfg.llm.get("model") or "").strip()
        if yaml_model:
            return yaml_model
    load_dotenv(dotenv_path=ENV_FILE, override=True)
    return os.getenv("GEMINI_MODEL", GEMINI_MODEL).strip() or GEMINI_MODEL


def _resolve_dir_from_env_or_cfg(env_name: str, fallback_rel: str) -> Path:
    env_val = os.getenv(env_name, "").strip()
    if env_val:
        return Path(env_val).expanduser()
    p = Path(fallback_rel).expanduser()
    return p if p.is_absolute() else (BASE_DIR / p)


_initial_cfg = get_app_config()

GEMINI_API_KEY = get_gemini_api_key()
GEMINI_MODEL = str(_initial_cfg.llm.get("model") or os.getenv("GEMINI_MODEL", "gemini-3.8-flash")).strip()

_first_source_path = next(
    (str(src.get("path", "")).strip() for src in _initial_cfg.log_sources if src.get("enabled", True) and src.get("path")),
    str(BASE_DIR / "data" / "sample_logs"),
)
LOG_DIR = _resolve_dir_from_env_or_cfg("LOG_DIR", _first_source_path)
SOURCES_FILE = Path(os.getenv("SOURCES_FILE", str(BASE_DIR / "data" / "sources.json"))).expanduser()
KNOWLEDGE_DIR = _resolve_dir_from_env_or_cfg("KNOWLEDGE_DIR", _initial_cfg.runbooks_path)

MAX_TOOL_ROUNDS = int(_initial_cfg.limits.get("max_tool_rounds", _env_int("MAX_TOOL_ROUNDS", 5)))
MAX_LOG_RESULTS = int(_initial_cfg.limits.get("max_log_results", _env_int("MAX_LOG_RESULTS", 100)))
DEMO_FALLBACK_ON_LLM_ERROR = bool(
    _initial_cfg.limits.get("demo_fallback_on_error", _env_bool("DEMO_FALLBACK_ON_LLM_ERROR", True))
)

# Read-only EMS integration settings (empty by default until client provides approved details)
EMS_HOST = os.getenv("EMS_HOST", "").strip()
EMS_PORT = _env_int("EMS_PORT", 7222)
EMS_USERNAME = os.getenv("EMS_USERNAME", "").strip()
EMS_TLS_ENABLED = _env_bool("EMS_TLS_ENABLED", False)
EMS_TRUSTSTORE_PATH = os.getenv("EMS_TRUSTSTORE_PATH", "").strip()

__all__ = [
    "AppConfig",
    "BASE_DIR",
    "CONFIG_YAML_PATH",
    "DEMO_FALLBACK_ON_LLM_ERROR",
    "EMS_HOST",
    "EMS_PORT",
    "EMS_TLS_ENABLED",
    "EMS_TRUSTSTORE_PATH",
    "EMS_USERNAME",
    "ENV_FILE",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "KNOWLEDGE_DIR",
    "LOG_DIR",
    "MAX_LOG_RESULTS",
    "MAX_TOOL_ROUNDS",
    "SOURCES_FILE",
    "clear_config_cache",
    "effective_model_name",
    "get_app_config",
    "get_gemini_api_key",
    "load_yaml_config",
]
