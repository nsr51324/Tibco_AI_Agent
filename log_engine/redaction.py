"""Regex-based sensitive credential, token, and MSISDN redaction before LLM calls."""
from __future__ import annotations

import re

# Conservative field-based and credential redaction before sending logs to any LLM.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        # Phone / MSISDN: 10–15 digit sequences not part of a longer number
        re.compile(r"(?<!\d)(\+?[0-9]{10,15})(?!\d)"),
        "[MSISDN]",
    ),
    (
        re.compile(r"(?i)(Bearer\s+|Basic\s+)[A-Za-z0-9._~+/=-]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|authorization)\s*[:=]\s*([^\s,;\"']+)"),
        r"\1=[REDACTED]",
    ),
    (
        re.compile(r"(?i)(msisdn|customer[_-]?id|subscriber[_-]?id|account[_-]?no|card[_-]?number|pan|iban|cvv)\s*[:=]\s*([^\s,;\"']+)"),
        r"\1=[REDACTED]",
    ),
    (
        # Redact credentials embedded in URLs like jdbc://user:pass@host or https://user:pass@host
        re.compile(r"(://[^:/\s]+:)[^@/\s]+(@)"),
        r"\1[REDACTED]\2",
    ),
]


def redact_sensitive_data(value: str) -> str:
    """Mask known credential, token, and customer-identifier patterns."""
    result = value
    for pattern, replacement in _PATTERNS:
        result = pattern.sub(replacement, result)
    return result
