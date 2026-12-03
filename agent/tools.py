"""Allow-listed read-only log retrieval tool schemas and argument validation."""
from __future__ import annotations

import json
import logging
from typing import Any

from google.genai import types

from config import MAX_LOG_RESULTS
from knowledge_base.kb_search import search_runbooks
from log_engine.search import get_incident_window, get_last_logs, get_logs_by_date, search_logs

logger = logging.getLogger("tibco_ai_agent.tools")

ALLOWED_TOOLS = {
    "get_last_logs",
    "search_logs",
    "get_logs_by_date",
    "get_incident_window",
    "search_runbooks",
}

GEMINI_TOOLS = types.Tool(
    function_declarations=[
        types.FunctionDeclaration(
            name="get_last_logs",
            description=(
                "Retrieve the newest log events across all categories. "
                "Use ONLY when the user asks for general latest/last N logs with NO category, severity, exception, or keyword filter. "
                "Never use get_last_logs when the user asks for JMS, EMS, ERRORs, failures, or specifies search_logs."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of logs to return; default 10; maximum 100."},
                    "server": {"type": "string", "description": "Optional exact server name filter, e.g. MTB01 or REC01."},
                },
                "required": [],
            },
        ),
        types.FunctionDeclaration(
            name="search_logs",
            description=(
                "Search actual log events by keyword, exception name, severity, category, or server. "
                "ALWAYS use search_logs (never replace with get_last_logs) when the user asks for JMS, EMS, errors, "
                "warnings, exceptions, failures, or explicitly requests search_logs—even if they say 'latest 20 JMS logs'."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keyword, exception, or phrase to find. Use empty string '' when filtering only by severity/category/server.",
                    },
                    "limit": {"type": "integer", "description": "Maximum number of matches; default 20; maximum 100."},
                    "severity": {"type": "string", "description": "Optional severity filter: INFO, WARN, ERROR, FATAL, CRITICAL."},
                    "category": {
                        "type": "string",
                        "description": "Optional category: JMS, EMS, JAVA, BW_ENGINE, HTTP, SSL_TLS, DATABASE, NETWORK, LINUX, HAWK, DEPLOYMENT, PERFORMANCE.",
                    },
                    "server": {"type": "string", "description": "Optional exact server name filter, e.g. MTB01 or REC01."},
                },
                "required": ["query"],
            },
        ),
        types.FunctionDeclaration(
            name="get_logs_by_date",
            description=(
                "Retrieve actual log events within an ISO date or datetime range in chronological order. "
                "Supports optional server, category, severity, and keyword filters."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "start_date": {"type": "string", "description": "Inclusive start date or datetime in ISO format, e.g. 2026-11-04 or 2026-11-25T14:30:00."},
                    "end_date": {"type": "string", "description": "Exclusive end datetime, or inclusive end date when date-only (YYYY-MM-DD)."},
                    "limit": {"type": "integer", "description": "Maximum number of records; default 100; maximum 100."},
                    "server": {"type": "string", "description": "Optional exact server name filter, e.g. MTB01 or REC01."},
                    "category": {"type": "string", "description": "Optional category filter, e.g. JMS or EMS."},
                    "severity": {"type": "string", "description": "Optional severity filter: INFO, WARN, ERROR, FATAL, CRITICAL."},
                    "query": {"type": "string", "description": "Optional keyword filter within the date range."},
                },
                "required": ["start_date", "end_date"],
            },
        ),
        types.FunctionDeclaration(
            name="get_incident_window",
            description=(
                "Retrieve all log events within a symmetric time window centred on a known incident timestamp. "
                "Use when the user mentions an incident at a specific time and you want events before and after that moment."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "center_time": {
                        "type": "string",
                        "description": "ISO datetime of the focal incident event, e.g. 2026-11-25T14:31:00.",
                    },
                    "minutes_before": {
                        "type": "integer",
                        "description": "Minutes before center_time to include; default 2.",
                    },
                    "minutes_after": {
                        "type": "integer",
                        "description": "Minutes after center_time to include; default 2.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of records; default 100; maximum 100.",
                    },
                },
                "required": ["center_time"],
            },
        ),
        types.FunctionDeclaration(
            name="search_runbooks",
            description=(
                "Search approved company runbooks in data/runbooks (read-only). "
                "Use whenever the user asks for resolution steps, remediation, troubleshooting steps, "
                "or how to fix an issue. Cite the returned document filename as source."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keywords describing the issue or error, e.g. 'JMS connection failure' or 'EMS queue backlog'.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of runbook excerpts to return; default 3; maximum 10.",
                    },
                },
                "required": ["query"],
            },
        ),
    ]
)

_MAX_TOOL_DICT_CHARS = 32000


def _validate_limit(raw_limit: Any, default: int) -> int:
    if raw_limit is None:
        return default
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, (int, float, str)):
        raise ValueError(f"Invalid 'limit' argument type: {type(raw_limit).__name__}")
    val = int(raw_limit)
    return max(1, min(val, MAX_LOG_RESULTS))


def execute_tool(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    """Validate tool name and arguments, then execute the allow-listed log tool."""
    if name not in ALLOWED_TOOLS:
        logger.warning("Blocked disallowed or unknown tool call: %s", name)
        return {"error": f"Tool '{name}' is not available."}

    args = dict(arguments or {})
    try:
        if name == "get_last_logs":
            validated: dict[str, Any] = {
                "limit": _validate_limit(args.get("limit"), default=10),
            }
            if args.get("server"):
                validated["server"] = str(args["server"]).strip()
            logger.info("Executing tool=%s args=%s", name, validated)
            return get_last_logs(**validated)

        if name == "search_logs":
            validated = {
                "query": str(args.get("query", "") or "").strip(),
                "limit": _validate_limit(args.get("limit"), default=20),
            }
            if args.get("severity"):
                validated["severity"] = str(args["severity"]).strip().upper()
            if args.get("category"):
                validated["category"] = str(args["category"]).strip().upper()
            if args.get("server"):
                validated["server"] = str(args["server"]).strip().upper()
            logger.info("Executing tool=%s args=%s", name, validated)
            return search_logs(**validated)

        if name == "get_logs_by_date":
            start_date = str(args.get("start_date", "") or "").strip()
            end_date = str(args.get("end_date", "") or "").strip()
            if not start_date or not end_date:
                return {"error": "Both 'start_date' and 'end_date' are required for get_logs_by_date."}
            validated = {
                "start_date": start_date,
                "end_date": end_date,
                "limit": _validate_limit(args.get("limit"), default=100),
            }
            if args.get("server"):
                validated["server"] = str(args["server"]).strip().upper()
            if args.get("category"):
                validated["category"] = str(args["category"]).strip().upper()
            if args.get("severity"):
                validated["severity"] = str(args["severity"]).strip().upper()
            if args.get("query"):
                validated["query"] = str(args["query"]).strip()
            logger.info("Executing tool=%s args=%s", name, validated)
            return get_logs_by_date(**validated)

        if name == "get_incident_window":
            center_time = str(args.get("center_time", "") or "").strip()
            if not center_time:
                return {"error": "'center_time' is required for get_incident_window."}
            validated = {
                "center_time": center_time,
                "minutes_before": int(args.get("minutes_before", 2)),
                "minutes_after": int(args.get("minutes_after", 2)),
                "limit": _validate_limit(args.get("limit"), default=100),
            }
            logger.info("Executing tool=%s args=%s", name, validated)
            return get_incident_window(**validated)

        if name == "search_runbooks":
            raw_query = args.get("query")
            if not isinstance(raw_query, str) or not raw_query.strip():
                return {"error": "'query' must be a non-empty string for search_runbooks."}
            clean_query = raw_query.strip()
            if len(clean_query) > 200:
                return {"error": "'query' exceeds maximum length of 200 characters."}
            raw_limit = args.get("limit")
            if raw_limit is None:
                lim = 3
            elif isinstance(raw_limit, bool) or not isinstance(raw_limit, (int, float, str)):
                raise ValueError(f"Invalid 'limit' argument type: {type(raw_limit).__name__}")
            else:
                lim = max(1, min(int(raw_limit), 10))
            logger.info("Executing tool=%s query=%r limit=%d", name, clean_query, lim)
            return search_runbooks(query=clean_query, limit=lim)
    except (TypeError, ValueError) as exc:
        logger.warning("Tool validation failed for %s (%s): %s", name, args, exc)
        return {"error": f"Invalid arguments for '{name}': {exc}"}

    return {"error": f"Tool '{name}' is not available."}


def trim_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    """Trim oversized record lists so the tool response fits comfortably in Gemini context."""
    serialized = json.dumps(result, ensure_ascii=False, default=str)
    if len(serialized) <= _MAX_TOOL_DICT_CHARS:
        return result

    trimmed = dict(result)
    records = list(trimmed.get("records", []))
    while records and len(json.dumps(trimmed, ensure_ascii=False, default=str)) > _MAX_TOOL_DICT_CHARS:
        records.pop()
        trimmed["records"] = records
        trimmed["returned"] = len(records)
        trimmed["truncated"] = True
    return trimmed
