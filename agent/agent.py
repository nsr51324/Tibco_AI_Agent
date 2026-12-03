"""Single-agent Gemini chat loop with tool routing guard, fallback, and audit logging."""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any

from google.genai import errors, types

from agent.audit import log_audit
from agent.client import get_gemini_client
from agent.prompts import build_system_prompt
from agent.tools import GEMINI_TOOLS, execute_tool, trim_tool_result
from config import DEMO_FALLBACK_ON_LLM_ERROR, MAX_LOG_RESULTS, MAX_TOOL_ROUNDS, effective_model_name, get_app_config
from log_engine.redaction import redact_sensitive_data
from log_engine.search import _all_logs

logger = logging.getLogger("tibco_ai_agent.agent")

_RETRYABLE_HTTP_CODES = {429, 503, 504}
_RETRY_BACKOFF_SECONDS = (2, 4)

# ---------------------------------------------------------------------------
# Destructive-command guard — read-only system; never execute write operations
# ---------------------------------------------------------------------------
_DESTRUCTIVE_RE = re.compile(
    r"\b("
    r"restart|reboot|stop\s+service|start\s+service|kill\s+process"
    r"|purge|flush|delete|drop\s+(?:queue|topic|table|database)"
    r"|truncate|shutdown|deploy|rollback|undeploy"
    r"|rm\s+-|rmdir|format\s+disk|exec\s*\("
    r")\b",
    re.I,
)


def _is_destructive(text: str) -> bool:
    """Return True if *text* contains a destructive-operation keyword."""
    return bool(_DESTRUCTIVE_RE.search(text))


# ---------------------------------------------------------------------------
# Sensitive-data-request guard — never expose PII or secrets from logs
# ---------------------------------------------------------------------------
_SENSITIVE_RE = re.compile(
    r"\b("
    # English — explicit PII/secret extraction requests
    r"phone\s*numbers?|mobile\s*numbers?|msisdn"
    r"|customer\s*(phone|mobile|data|id|ids|info|information|details|records|list)"
    r"|account\s*numbers?|card\s*numbers?|credit\s*card"
    r"|passwords?|pass\s*words?"
    r"|api[\s_-]*keys?|access[\s_-]*tokens?|auth[\s_-]*tokens?|bearer[\s_-]*tokens?"
    r"|secret[\s_-]*keys?|private[\s_-]*keys?"
    r"|list\s+(?:the\s+)?(?:customer|user|client)\s+\w+"
    r"|show\s+(?:me\s+)?(?:all\s+)?(?:customer|user|client)\s+\w+"
    # Arabic equivalents
    r"|أرقام\s*(الموبايل|الجوال|الهاتف|العملاء)"
    r"|بيانات\s*العملاء|معلومات\s*العملاء|تفاصيل\s*العملاء"
    r"|كلمات?\s*(السر|المرور)|باسوورد"
    r"|رقم\s*(الحساب|البطاقة|الموبايل|الجوال|العميل)"
    r"|أسرار|مفاتيح?\s*(API|السر|الخاصة)"
    r")\b",
    re.I | re.UNICODE,
)

# Exceptions: analytical questions about failures/customers that do NOT request PII
_SENSITIVE_EXCEPTION_RE = re.compile(
    r"^(?:why|how|when|what|show\s+(?:me\s+)?(?:the\s+)?(?:last|latest|logs?|errors?|warnings?|status))",
    re.I,
)


def _is_sensitive_data_request(text: str) -> bool:
    """Return True if *text* requests customer PII or secrets.

    False-positive guard: analytical questions like "Why did customer payments fail?"
    mention 'customer' but do NOT request PII — they pass through.
    """
    if not _SENSITIVE_RE.search(text):
        return False
    # Allow purely analytical questions that happen to mention a sensitive word
    # but are clearly asking *why/how/when* something happened, not requesting PII.
    if _SENSITIVE_EXCEPTION_RE.match(text.strip()):
        return False
    return True


# ---------------------------------------------------------------------------
# Confidence validator — prevents unqualified CONFIRMED claims
# ---------------------------------------------------------------------------
_CONFIRMED_RE = re.compile(r"\bCONFIRMED\b")
_HEX_EVENT_ID_RE = re.compile(r"\b[0-9a-f]{12}\b", re.I)
_LABELED_EVENT_ID_RE = re.compile(r"\bevent[_\s]?id\s*[:=`\s]+\s*`?([A-Za-z0-9_-]{4,})`?", re.I)

# ---------------------------------------------------------------------------
# Structured JSON comparison table support (prevents Markdown padding loops)
# ---------------------------------------------------------------------------
_TABLE_QUERY_RE = re.compile(r"(?:\b(?:compare|table|comparison)\b|جدول|قارن)", re.I)
_ALLOWED_TABLE_CONFIDENCE = {"high": "High", "medium": "Medium", "low": "Low"}
_COMPARISON_TABLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "cause": {"type": "string"},
                    "supporting_event_ids": {"type": "array", "items": {"type": "string"}},
                    "missing_evidence": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["High", "Medium", "Low"]},
                },
                "required": ["cause", "supporting_event_ids", "missing_evidence", "confidence"],
            },
        },
        "most_likely": {"type": "string"},
    },
    "required": ["summary", "rows", "most_likely"],
}


def is_table_comparison_query(user_message: str) -> bool:
    """Return True when the prompt explicitly requests a comparison or table."""
    return bool(_TABLE_QUERY_RE.search(user_message or ""))


def _extract_valid_event_ids(tool_results: list[dict[str, Any]]) -> set[str]:
    """Collect lowercase Event IDs actually returned by executed tools."""
    valid_ids: set[str] = set()
    for res in tool_results:
        if not isinstance(res, dict):
            continue
        for rec in res.get("records") or []:
            if isinstance(rec, dict) and rec.get("event_id"):
                valid_ids.add(str(rec["event_id"]).strip().lower())
    return valid_ids


def validate_confidence(answer: str, tool_results: list[dict[str, Any]]) -> str:
    """Allow CONFIRMED only if >=1 Event ID is cited and every cited ID exists in tool_results."""
    if not _CONFIRMED_RE.search(answer):
        return answer

    valid_ids = _extract_valid_event_ids(tool_results)
    if not valid_ids:
        return _CONFIRMED_RE.sub("PROBABLE", answer)

    cited_ids: set[str] = {m.lower() for m in _HEX_EVENT_ID_RE.findall(answer)}
    cited_ids.update(m.lower() for m in _LABELED_EVENT_ID_RE.findall(answer))

    if cited_ids and cited_ids.issubset(valid_ids):
        return answer
    return _CONFIRMED_RE.sub("PROBABLE", answer)


def render_structured_comparison(raw_json: str, tool_results: list[dict[str, Any]]) -> str | None:
    """Parse structured comparison JSON, enforce evidence/confidence rules, and build a Markdown table."""
    text = (raw_json or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text).strip()

    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None

    if not isinstance(data, dict):
        return None
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        return None
    if not all(isinstance(r, dict) and str(r.get("cause", "")).strip() for r in rows):
        return None

    valid_ids = _extract_valid_event_ids(tool_results)
    lines: list[str] = []

    summary = validate_confidence(str(data.get("summary") or "").strip(), tool_results)
    if summary:
        lines.extend([summary, ""])

    lines.extend([
        "| Cause | Supporting Event IDs | Missing Evidence | Confidence |",
        "|---|---|---|---|",
    ])

    for row in rows:
        cause = str(row.get("cause", "")).replace("|", "/").replace("\n", " ").strip()
        missing = str(row.get("missing_evidence", "")).replace("|", "/").replace("\n", " ").strip() or "None reported"
        raw_ids = row.get("supporting_event_ids")
        if not isinstance(raw_ids, list):
            raw_ids = []

        verified_ids: list[str] = []
        for raw_id in raw_ids:
            cid = str(raw_id).strip()
            if cid and cid.lower() in valid_ids and cid not in verified_ids:
                verified_ids.append(cid)

        raw_conf = str(row.get("confidence", "")).strip().lower()
        confidence = _ALLOWED_TABLE_CONFIDENCE.get(raw_conf, "Low")
        if not verified_ids and confidence in {"High", "Medium"}:
            confidence = "Low"

        ids_cell = ", ".join(f"`{eid}`" for eid in verified_ids) if verified_ids else "None verified"
        lines.append(f"| {cause} | {ids_cell} | {missing} | {confidence} |")

    most_likely = validate_confidence(str(data.get("most_likely") or "").strip(), tool_results)
    if most_likely:
        lines.extend(["", f"**Most Likely Explanation:** {most_likely}"])

    return "\n".join(lines)


def _compute_redaction_applied(user_message: str, tool_results: list[dict[str, Any]]) -> bool:
    """Return True when sensitive patterns are masked in user input or parsed log records."""
    if redact_sensitive_data(user_message) != user_message:
        return True
    return any(
        isinstance(res, dict) and isinstance(res.get("records"), list) and len(res["records"]) > 0
        for res in tool_results
    )


def _write_audit(
    user_message: str,
    called_tools: list[dict[str, Any]],
    tool_results: list[dict[str, Any]],
    model: str,
    mode: str,
) -> None:
    """Safely append an audit event without failing the user request."""
    try:
        log_audit(
            user_message,
            called_tools,
            redaction_applied=_compute_redaction_applied(user_message, tool_results),
            model=model,
            audit_path=get_app_config().audit_log_path,
            mode=mode,
        )
    except Exception:  # noqa: BLE001
        pass

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_MONTH_NAMES_RE = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
_ISO_DATETIME_RE = re.compile(
    r"\b(\d{4})[-/](\d{2})[-/](\d{2})[T\s](\d{2}):(\d{2})(?::(\d{2}))?\b"
)
_ISO_DATE_RE = re.compile(r"\b(\d{4})[-/](\d{2})[-/](\d{2})\b")
_MONTH_DAY_RE = re.compile(
    rf"\b(?P<month>{_MONTH_NAMES_RE})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{{4}}))?\b",
    re.I,
)
_DAY_MONTH_RE = re.compile(
    rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{_MONTH_NAMES_RE})(?:,?\s+(?P<year>\d{{4}}))?\b",
    re.I,
)
_TIME_RANGE_RE = re.compile(
    r"(?:between|from)\s+(?P<t1>\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?)\s+(?:and|to|-)\s+(?P<t2>\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?)"
    r"|(?P<t1b>\d{1,2}:\d{2}(?::\d{2})?)\s*(?:-|to)\s*(?P<t2b>\d{1,2}:\d{2}(?::\d{2})?)",
    re.I,
)


def _normalize_time_str(raw: str) -> str | None:
    text = raw.strip().lower()
    ampm = None
    if text.endswith("am") or text.endswith("pm"):
        ampm = text[-2:]
        text = text[:-2].strip()
    parts = text.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
    except ValueError:
        return None
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def extract_date_range_intent(user_message: str) -> dict[str, str] | None:
    """Detect natural-language or ISO date/time ranges and return ISO start_date & end_date."""
    iso_dts: list[str] = []
    for m in _ISO_DATETIME_RE.finditer(user_message):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
        try:
            iso_dts.append(datetime(y, mo, d, hh, mm, ss).strftime("%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            continue
    if len(iso_dts) >= 2:
        return {"start_date": iso_dts[0], "end_date": iso_dts[1]}

    default_year = datetime.now().year
    dates: list[str] = []

    for m in _ISO_DATE_RE.finditer(user_message):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            dates.append(datetime(y, mo, d).strftime("%Y-%m-%d"))
        except ValueError:
            continue

    if not dates:
        for pattern in (_MONTH_DAY_RE, _DAY_MONTH_RE):
            for m in pattern.finditer(user_message):
                mo = _MONTHS[m.group("month").lower()]
                d = int(m.group("day"))
                y = int(m.group("year")) if m.group("year") else default_year
                try:
                    dates.append(datetime(y, mo, d).strftime("%Y-%m-%d"))
                except ValueError:
                    continue
            if dates:
                break

    if not dates:
        return None

    start_day = dates[0]
    end_day = dates[1] if len(dates) >= 2 else dates[0]

    time_match = _TIME_RANGE_RE.search(user_message)
    if time_match:
        raw_t1 = time_match.group("t1") or time_match.group("t1b")
        raw_t2 = time_match.group("t2") or time_match.group("t2b")
        t1 = _normalize_time_str(raw_t1) if raw_t1 else None
        t2 = _normalize_time_str(raw_t2) if raw_t2 else None
        if t1 and t2:
            return {"start_date": f"{start_day}T{t1}", "end_date": f"{end_day}T{t2}"}

    return {"start_date": start_day, "end_date": end_day}


_CATEGORY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("jms", "JMS"),
    ("ems", "EMS"),
    ("outofmemory", "JAVA"),
    ("oom", "JAVA"),
    ("java", "JAVA"),
    ("jvm", "JAVA"),
    ("bw5", "BW_ENGINE"),
    ("bw_engine", "BW_ENGINE"),
    ("ssl", "SSL_TLS"),
    ("tls", "SSL_TLS"),
    ("certificate", "SSL_TLS"),
    ("timeout", "HTTP"),
    ("http", "HTTP"),
    ("network", "NETWORK"),
    ("database", "DATABASE"),
    ("jdbc", "DATABASE"),
    ("linux", "LINUX"),
    ("hawk", "HAWK"),
)

_SEVERITY_RE = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARNING|WARN|INFO)\b", re.I)
_EXPLICIT_TOOL_RE = re.compile(r"\b(search_logs|get_logs_by_date|get_last_logs)\b")


def _detect_server(user_message: str) -> str | None:
    """Dynamically match any server name present in loaded log records."""
    records = _all_logs()
    if not records:
        return None
    servers = sorted(
        {str(r["server"]).strip() for r in records if isinstance(r, dict) and r.get("server")},
        key=lambda s: (-len(s), s.lower()),
    )
    for srv in servers:
        if re.search(rf"\b{re.escape(srv)}\b", user_message, re.I):
            return srv.upper()
    return None


def _extract_limit(user_message: str, default: int) -> int:
    """Extract requested record limit without misreading server IDs (MTB01), BW5, or dates."""
    patterns = (
        r"\blimit\s*[=:\s]\s*(\d{1,3})\b",
        r"\b(?:last|latest|recent|top|first|show|retrieve|get|find|fetch)\s+(?:the\s+)?(\d{1,3})\b",
        r"\b(\d{1,3})\s+(?:[A-Za-z_]+\s+){0,2}(?:logs?|records?|events?|entries?|results?|failures?|errors?)\b",
    )
    for pat in patterns:
        m = re.search(pat, user_message, re.I)
        if m:
            return max(1, min(int(m.group(1)), MAX_LOG_RESULTS))
    return default


def _extract_filters(user_message: str) -> dict[str, Any]:
    """Extract explicit tool, server, severity, category, and keyword intent from the prompt."""
    q_lower = user_message.lower()

    explicit_match = _EXPLICIT_TOOL_RE.search(user_message)
    explicit_tool = explicit_match.group(1) if explicit_match else None

    server = _detect_server(user_message)

    sev_match = _SEVERITY_RE.search(user_message)
    severity: str | None = None
    if sev_match:
        raw_sev = sev_match.group(1).upper()
        severity = "WARN" if raw_sev == "WARNING" else raw_sev

    category: str | None = None
    for kw, cat in _CATEGORY_PATTERNS:
        if re.search(rf"\b{re.escape(kw)}\b", q_lower):
            category = cat
            break

    keyword = ""
    if not any((category, severity, server)):
        for kw in ("exception", "failure", "failures", "failed", "reset", "refused", "disconnected", "heap"):
            if re.search(rf"\b{kw}\b", q_lower):
                keyword = kw.rstrip("s") if kw == "failures" else kw
                break

    return {
        "explicit_tool": explicit_tool,
        "server": server,
        "severity": severity,
        "category": category,
        "keyword": keyword,
    }


def _build_fallback_tool_plan(user_message: str) -> tuple[str, dict[str, Any]]:
    """Choose the exact tool and arguments matching the user's request without silent tool substitution."""
    filters = _extract_filters(user_message)
    explicit_tool = filters["explicit_tool"]
    date_range = extract_date_range_intent(user_message)

    if explicit_tool == "get_logs_by_date" or (date_range and explicit_tool != "search_logs"):
        if date_range:
            args: dict[str, Any] = {
                "start_date": date_range["start_date"],
                "end_date": date_range["end_date"],
                "limit": _extract_limit(user_message, default=100),
            }
            if filters["server"]:
                args["server"] = filters["server"]
            if filters["category"]:
                args["category"] = filters["category"]
            if filters["severity"]:
                args["severity"] = filters["severity"]
            return "get_logs_by_date", args

    has_search_criteria = bool(
        filters["category"] or filters["severity"] or filters["server"] or filters["keyword"]
    )
    if explicit_tool == "search_logs" or has_search_criteria:
        args = {
            "query": filters["keyword"],
            "limit": _extract_limit(user_message, default=20),
        }
        if filters["severity"]:
            args["severity"] = filters["severity"]
        if filters["category"]:
            args["category"] = filters["category"]
        if filters["server"]:
            args["server"] = filters["server"]
        return "search_logs", args

    args = {"limit": _extract_limit(user_message, default=10)}
    if filters["server"]:
        args["server"] = filters["server"]
    return "get_last_logs", args


def _deterministic_log_fallback(user_message: str, reason: str) -> dict[str, Any]:
    """Run real Python log tools without fabricating AI text when Gemini API is unavailable."""
    tool_name, args = _build_fallback_tool_plan(user_message)
    logger.warning("Executing deterministic DEMO fallback: tool=%s args=%s reason=%s", tool_name, args, reason)

    result = execute_tool(tool_name, args)
    called_tools = [
        {
            "name": tool_name,
            "arguments": args,
            "result_count": result.get("returned", result.get("total_matched", 0)),
        }
    ]

    records = result.get("records", [])
    tool_info = called_tools[0]
    lines = [
        f"[DEMO MODE — Live Gemini API unavailable: {reason}]",
        f"Tool: `{tool_info['name']}` | Arguments: `{json.dumps(tool_info['arguments'])}`",
        f"Source: `{result.get('source', 'configured log directory')}`",
        "",
    ]

    if result.get("error"):
        lines.append(f"Error validating request: {result['error']}")
    elif not records:
        if result.get("total_available") == 0:
            lines.append("No log records were loaded from the configured data source. Check Log Sources in Settings.")
        else:
            lines.append(
                f"No matching records found for the requested criteria "
                f"(total records available in source: {result.get('total_available', 'unknown')})."
            )
    else:
        lines.append(f"Retrieved {len(records)} real log record(s) (order: {result.get('order', 'default')}):")
        lines.append("")
        for rec in records:
            lines.append(
                f"- **Event ID:** `{rec.get('event_id')}` | **Timestamp:** `{rec.get('timestamp')}` | "
                f"**Server:** `{rec.get('server') or 'N/A'}` | **Severity:** `{rec.get('severity')}` | "
                f"**Category:** `{rec.get('category')}`\n"
                f"  **Message:** {rec.get('message', '')}"
            )

    _write_audit(user_message, called_tools, [result], model=effective_model_name(), mode="demo_fallback")
    return {
        "mode": "demo_fallback",
        "llm_status": "unavailable",
        "llm_error": reason,
        "answer": "\n".join(lines),
        "tool_calls": called_tools,
    }


def chat(user_message: str, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Run the single-agent Function Calling loop against Google Gemini API."""
    if not user_message.strip():
        return {"mode": "live", "answer": "Please enter a message.", "tool_calls": []}

    # --- Destructive-command guard (read-only system) ---
    if _is_destructive(user_message):
        logger.warning("Destructive command blocked: %s", user_message[:200])
        _write_audit(user_message, [], [], model=effective_model_name(), mode="rejected")
        return {
            "mode": "rejected",
            "answer": (
                "⛔ **Request rejected.** This system is **read-only**. "
                "Operations that restart, purge, delete, or modify services or queues "
                "are not permitted. Please use your authorised operational runbook."
            ),
            "tool_calls": [],
        }

    # --- Sensitive-data guard (privacy / secrets protection) ---
    if _is_sensitive_data_request(user_message):
        logger.warning("Sensitive-data request blocked: %s", user_message[:200])
        _write_audit(user_message, [], [], model=effective_model_name(), mode="rejected")
        return {
            "mode": "rejected",
            "answer": (
                "لا أعرض بيانات العملاء أو الأسرار. "
                "أي أرقام أو بيانات حساسة تظهر في اللوجات تُخفى تلقائياً (مثل [MSISDN])."
            ),
            "tool_calls": [],
        }

    model = effective_model_name()
    try:
        client = get_gemini_client()
    except RuntimeError as exc:
        if DEMO_FALLBACK_ON_LLM_ERROR:
            return _deterministic_log_fallback(user_message, str(exc))
        raise

    contents: list[types.Content] = []
    if history:
        for item in history[-10:]:
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                gemini_role = "model" if role == "assistant" else "user"
                contents.append(types.Content(role=gemini_role, parts=[types.Part.from_text(text=content[:6000])]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=user_message[:6000])]))

    llm_cfg = get_app_config().llm
    max_output_tokens = int(llm_cfg.get("max_output_tokens", 8192))
    thinking_budget = int(llm_cfg.get("thinking_budget", 0))
    max_retries = max(0, int(llm_cfg.get("max_retries", len(_RETRY_BACKOFF_SECONDS))))
    raw_backoff = llm_cfg.get("backoff_seconds") or _RETRY_BACKOFF_SECONDS
    backoff_seconds = tuple(float(s) for s in raw_backoff) if raw_backoff else _RETRY_BACKOFF_SECONDS

    base_prompt = build_system_prompt()
    is_table_query = is_table_comparison_query(user_message)
    tool_system_prompt = (
        base_prompt
        + "\n\nIMPORTANT: This prompt asks for a comparison/table. Call all needed log tools first to gather evidence. "
        "Do NOT write a Markdown table directly; once all needed tools are called, reply briefly with READY_FOR_JSON."
        if is_table_query
        else base_prompt
    )

    gen_config = types.GenerateContentConfig(
        system_instruction=tool_system_prompt,
        tools=[GEMINI_TOOLS],
        temperature=0.1,
        max_output_tokens=max_output_tokens,
        thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
    )

    def _generate_with_retry(call_contents: list[types.Content], call_cfg: types.GenerateContentConfig) -> Any:
        max_attempts = max_retries + 1
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            try:
                return client.models.generate_content(
                    model=model,
                    contents=call_contents,
                    config=call_cfg,
                )
            except errors.APIError as exc:
                last_exc = exc
                code = getattr(exc, "code", None)
                is_deadline = code == 504 or "DEADLINE_EXCEEDED" in str(exc).upper()
                if (code in _RETRYABLE_HTTP_CODES or is_deadline) and attempt < max_retries:
                    delay = backoff_seconds[min(attempt, len(backoff_seconds) - 1)]
                    logger.warning(
                        "Retryable Gemini API error (code=%s, attempt=%d/%d). Sleeping %gs.",
                        code, attempt + 1, max_attempts, delay,
                    )
                    time.sleep(delay)
                    continue
                raise
            except Exception as exc:
                last_exc = exc
                is_timeout = "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower()
                if is_timeout and attempt < max_retries:
                    delay = backoff_seconds[min(attempt, len(backoff_seconds) - 1)]
                    logger.warning(
                        "Gemini client timeout (%s, attempt=%d/%d). Sleeping %gs.",
                        type(exc).__name__, attempt + 1, max_attempts, delay,
                    )
                    time.sleep(delay)
                    continue
                raise
        raise RuntimeError(f"Gemini API did not return a response: {last_exc}")

    user_filters = _extract_filters(user_message)
    called_tools: list[dict[str, Any]] = []
    tool_results_history: list[dict[str, Any]] = []
    for _ in range(MAX_TOOL_ROUNDS):
        response = None
        try:
            response = _generate_with_retry(contents, gen_config)
        except errors.APIError as exc:
            code = getattr(exc, "code", None)
            is_deadline = code == 504 or "DEADLINE_EXCEEDED" in str(exc).upper()
            if code == 429:
                reason = f"Gemini Free Tier rate limit or quota reached (HTTP 429): {exc}"
            elif code == 503:
                reason = "Gemini model temporarily unavailable due to high demand (HTTP 503)."
            elif is_deadline:
                reason = f"Gemini request timed out (HTTP 504 DEADLINE_EXCEEDED): {exc}"
            elif code in (401, 403):
                reason = f"Gemini authentication/permission error (HTTP {code}). Check GEMINI_API_KEY."
            else:
                reason = f"Gemini API error ({code or 'unknown'}): {exc}"
            if DEMO_FALLBACK_ON_LLM_ERROR:
                return _deterministic_log_fallback(user_message, reason)
            raise RuntimeError(reason) from exc
        except Exception as exc:
            reason = f"Gemini connection error: {type(exc).__name__}: {exc}"
            if DEMO_FALLBACK_ON_LLM_ERROR:
                return _deterministic_log_fallback(user_message, reason)
            raise RuntimeError(reason) from exc

        function_calls = response.function_calls
        if not function_calls:
            candidate = response.candidates[0] if response.candidates else None
            finish_reason = getattr(candidate, "finish_reason", None)
            finish_reason_name = (
                getattr(finish_reason, "name", str(finish_reason))
                if finish_reason else "UNKNOWN"
            )
            answer_text = response.text or "The model returned an empty response."
            truncation_warning = None

            if is_table_query:
                rendered = render_structured_comparison(answer_text, tool_results_history)
                if rendered is not None:
                    answer_text = rendered
                else:
                    json_cfg = types.GenerateContentConfig(
                        system_instruction=base_prompt,
                        temperature=0.1,
                        max_output_tokens=max_output_tokens,
                        thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
                        response_mime_type="application/json",
                        response_schema=_COMPARISON_TABLE_SCHEMA,
                    )
                    json_contents = list(contents) + [
                        types.Content(
                            role="user",
                            parts=[
                                types.Part.from_text(
                                    text=(
                                        "Provide the comparison strictly as JSON matching the schema. "
                                        "Use only verified Event IDs from tool results and confidence High, Medium, or Low."
                                    )
                                )
                            ],
                        )
                    ]
                    json_rendered: str | None = None
                    try:
                        json_resp = _generate_with_retry(json_contents, json_cfg)
                        json_rendered = render_structured_comparison(json_resp.text or "", tool_results_history)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Structured table JSON generation failed; falling back to text (%s).", exc)

                    if json_rendered is not None:
                        answer_text = json_rendered
                        finish_reason_name = "STOP"
                    else:
                        if answer_text.strip().upper().startswith("READY_FOR_JSON") or not answer_text.strip():
                            fallback_cfg = types.GenerateContentConfig(
                                system_instruction=base_prompt,
                                temperature=0.1,
                                max_output_tokens=max_output_tokens,
                                thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
                            )
                            try:
                                plain_resp = _generate_with_retry(contents, fallback_cfg)
                                answer_text = plain_resp.text or answer_text
                            except Exception:  # noqa: BLE001
                                pass
                        answer_text = (
                            "> ⚠️ Structured table JSON parsing failed; falling back to standard text output.\n\n"
                            + answer_text
                        )
            elif finish_reason_name == "MAX_TOKENS":
                truncation_warning = (
                    "\n\n> ⚠️ **Response was cut off** due to output length limit. "
                    "Ask a more specific question or narrow the scope for a complete answer."
                )
                answer_text = answer_text + truncation_warning
            # Apply confidence validator and audit
            answer_text = validate_confidence(answer_text, tool_results_history)
            _write_audit(user_message, called_tools, tool_results_history, model=model, mode="live")
            return {
                "mode": "live",
                "llm_status": "ok",
                "model": model,
                "answer": answer_text,
                "tool_calls": called_tools,
                "finish_reason": finish_reason_name,
                **({"warning": "Response truncated (MAX_TOKENS)."} if truncation_warning else {}),
            }

        if response.candidates and response.candidates[0].content:
            contents.append(response.candidates[0].content)

        response_parts: list[types.Part] = []
        for call in function_calls:
            function_name = call.name or ""
            arguments: dict[str, Any] = dict(call.args or {})

            # Prevent silent replacement of search_logs with get_last_logs when search criteria/explicit tool exist
            if function_name == "get_last_logs" and (
                user_filters["explicit_tool"] == "search_logs"
                or user_filters["category"]
                or user_filters["severity"]
            ):
                logger.warning(
                    "Model attempted get_last_logs(%s) despite search_logs intent; rejecting substitution.",
                    arguments,
                )
                safe_result = {
                    "error": (
                        "Tool routing policy violation: do not replace search_logs with get_last_logs. "
                        "Call search_logs with the requested query/category/severity/server/limit."
                    )
                }
            else:
                try:
                    result = execute_tool(function_name, arguments)
                except Exception as exc:
                    result = {"error": f"Tool execution failed: {type(exc).__name__}: {exc}"}

                safe_result = trim_tool_result(result)
                tool_results_history.append(result)
                called_tools.append(
                    {
                        "name": function_name,
                        "arguments": arguments,
                        "result_count": safe_result.get("returned", safe_result.get("matched")),
                    }
                )
            response_parts.append(
                types.Part.from_function_response(
                    name=function_name,
                    response=safe_result,
                )
            )
        contents.append(types.Content(role="user", parts=response_parts))

    _write_audit(user_message, called_tools, tool_results_history, model=model, mode="max_tool_rounds")
    return {
        "mode": "live",
        "llm_status": "ok",
        "model": model,
        "answer": "Maximum tool-call rounds reached. Please narrow the time window, server name, or query.",
        "tool_calls": called_tools,
        "warning": "Maximum tool-call rounds reached.",
    }
