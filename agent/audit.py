"""Audit logging: append one JSONL line per chat turn, never logging raw sensitive data."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from log_engine.redaction import redact_sensitive_data

logger = logging.getLogger("tibco_ai_agent.audit")

_AUDIT_FIELDS_BLOCKLIST = frozenset({"api_key", "password", "secret", "token"})


def log_audit(
    question: str,
    tools_called: list[dict[str, Any]],
    redaction_applied: bool,
    model: str,
    audit_path: str = "logs/audit.jsonl",
    mode: str = "live",
) -> None:
    """Append one JSONL audit record per chat turn.

    Sensitive fields are never written.  The question is truncated to 500 chars
    so we do not persist user PII beyond what is needed for debugging.
    """
    path = Path(audit_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Cannot create audit log directory %s: %s", path.parent, exc)
        return

    # Sanitize tool args: drop any key that looks like a credential
    safe_tools: list[dict[str, Any]] = []
    for t in tools_called:
        safe_args = {
            k: v
            for k, v in (t.get("arguments") or {}).items()
            if k.lower() not in _AUDIT_FIELDS_BLOCKLIST
        }
        safe_tools.append(
            {
                "name": t.get("name", "unknown"),
                "result_count": t.get("result_count"),
                "arguments": safe_args,
            }
        )

    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "model": model,
        "question_len": len(question),
        "question_preview": redact_sensitive_data(question[:500]),
        "tools": safe_tools,
        "redaction_applied": redaction_applied,
    }

    try:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.warning("Failed to write audit log to %s: %s", path, exc)
