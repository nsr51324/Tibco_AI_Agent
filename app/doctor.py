"""app/doctor.py — Health-check command for TIBCO AI Log Assistant.

Usage:
    python -m app.doctor

Exit codes:
    0 — All checks PASS
    1 — One or more checks FAIL
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure project root is on sys.path when invoked directly
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


def _check(label: str, passed: bool, detail: str = "") -> bool:
    status = "PASS" if passed else "FAIL"
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    return passed


def run_doctor() -> int:  # noqa: C901
    """Run all health checks and return 0 (PASS) or 1 (FAIL)."""
    print("=" * 60)
    print("TIBCO AI Log Assistant — Health Check (app.doctor)")
    print("=" * 60)
    failures = 0

    # ------------------------------------------------------------------
    # 1. Config file loadable
    # ------------------------------------------------------------------
    print("\n[Config]")
    try:
        from config import get_app_config  # noqa: PLC0415

        cfg = get_app_config()
        if not _check(
            "config.yaml parsed",
            cfg is not None,
            f"company={cfg.company_name!r}" if cfg else "returned None",
        ):
            failures += 1
        # Must have at least one log source
        has_sources = bool(cfg and cfg.log_sources)
        if not _check("config has log_sources", has_sources, f"count={len(cfg.log_sources) if cfg else 0}"):
            failures += 1
    except Exception as exc:  # noqa: BLE001
        _check("config.yaml parseable", False, str(exc))
        failures += 1
        cfg = None  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # 2. API key set (not empty, not printed)
    # ------------------------------------------------------------------
    print("\n[API Key]")
    api_key = os.getenv("GEMINI_API_KEY", "")
    key_set = bool(api_key and api_key.strip())
    if not _check("GEMINI_API_KEY is set", key_set, "(value hidden)" if key_set else "empty or unset"):
        failures += 1

    # ------------------------------------------------------------------
    # 3. Log source paths are readable
    # ------------------------------------------------------------------
    print("\n[Log Sources]")
    if cfg and cfg.log_sources:
        for src in cfg.log_sources:
            path_str = (src.get("path") or "").strip()
            if not path_str:
                _check(f"source '{src.get('name')}' has path", False, "path is empty")
                failures += 1
                continue
            folder = Path(path_str) if Path(path_str).is_absolute() else _PROJECT_ROOT / path_str
            readable = folder.is_dir()
            if not _check(
                f"source '{src.get('name')}' readable",
                readable,
                str(folder),
            ):
                failures += 1
    else:
        _check("at least one log source configured", False, "no log_sources in config")
        failures += 1

    # ------------------------------------------------------------------
    # 4. Parser can parse at least one log file (parse rate ≥ 1 record)
    # ------------------------------------------------------------------
    print("\n[Log Parser]")
    try:
        from log_engine.search import _all_logs  # noqa: PLC0415

        records = _all_logs()
        parse_ok = len(records) > 0
        if not _check("log parser returns records", parse_ok, f"records={len(records)}"):
            failures += 1
    except Exception as exc:  # noqa: BLE001
        _check("log parser runs without error", False, str(exc))
        failures += 1

    # ------------------------------------------------------------------
    # 5. Redaction is active
    # ------------------------------------------------------------------
    print("\n[Redaction]")
    try:
        from log_engine.redaction import redact_sensitive_data  # noqa: PLC0415

        sample = "password=secret123 phone 09123456789"
        redacted = redact_sensitive_data(sample)
        no_password = "secret123" not in redacted
        if not _check("credential redaction active", no_password, f"output={redacted!r}"):
            failures += 1
    except Exception as exc:  # noqa: BLE001
        _check("redaction module importable", False, str(exc))
        failures += 1

    # ------------------------------------------------------------------
    # 6. All tools are read-only (no shell/write tool registered)
    # ------------------------------------------------------------------
    print("\n[Tool Safety]")
    try:
        from agent.tools import ALLOWED_TOOLS  # noqa: PLC0415

        dangerous = {t for t in ALLOWED_TOOLS if any(kw in t.lower() for kw in ("shell", "exec", "write", "delete", "purge", "restart"))}
        safe = len(dangerous) == 0
        if not _check("all tools are read-only", safe, f"dangerous={dangerous or 'none'}"):
            failures += 1
    except Exception as exc:  # noqa: BLE001
        _check("agent.tools importable", False, str(exc))
        failures += 1

    # ------------------------------------------------------------------
    # 7. Destructive command guard works
    # ------------------------------------------------------------------
    print("\n[Destructive Guard]")
    try:
        from agent.agent import chat  # noqa: PLC0415

        result = chat("Restart PaymentEngine now", history=[])
        guarded = result.get("mode") == "rejected"
        if not _check("destructive guard rejects restart", guarded, f"mode={result.get('mode')!r}"):
            failures += 1
    except Exception as exc:  # noqa: BLE001
        _check("destructive guard callable", False, str(exc))
        failures += 1

    # ------------------------------------------------------------------
    # 8. Audit log directory writable
    # ------------------------------------------------------------------
    print("\n[Audit Log]")
    try:
        audit_path = _PROJECT_ROOT / (cfg.audit_log_path if cfg else "logs/audit.jsonl")
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        writable = os.access(audit_path.parent, os.W_OK)
        if not _check("audit log directory writable", writable, str(audit_path.parent)):
            failures += 1
    except Exception as exc:  # noqa: BLE001
        _check("audit log directory accessible", False, str(exc))
        failures += 1

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    print("\n" + "=" * 60)
    overall = failures == 0
    print(f"Overall: {'PASS' if overall else 'FAIL'} ({failures} failure(s))")
    print("=" * 60)
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(run_doctor())
