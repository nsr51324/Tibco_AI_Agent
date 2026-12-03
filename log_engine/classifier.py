"""Rule-based technical error classifier for parsed log events."""
from __future__ import annotations

CATEGORY_PATTERNS: dict[str, tuple[str, ...]] = {
    "JMS": ("jms", "javax.jms", "jmsconnection", "jmsexception", "session is closed", "createSession"),
    "EMS": ("tibems", "component=ems", "[ems server]", "[ems ft]", "ems server", "ems ft", "queue full", "consumer inactive", "overflow risk", "depth:"),
    "JAVA": ("nullpointerexception", "outofmemoryerror", "java.lang", "classnotfoundexception", "gc overhead limit", "heap space", "component=jvm"),
    "BW_ENGINE": ("com.tibco.pe", "businessworks", "bw engine", "process execution", "engineexception", "component=bw5"),
    "HTTP": ("http 500", "http 502", "http 503", "http 504", "sockettimeoutexception", "connect timed out", "read timed out", "gateway timeout", "component=http"),
    "SSL_TLS": ("sslhandshakeexception", "certificate", "truststore", "pkix path", "certificate_expired", "suncertpathbuilderexception", "component=ssl"),
    "DATABASE": ("sqlexception", "sqlstate", "connection pool", "jdbc", "ora-", "deadlock"),
    "NETWORK": ("connection reset", "no route to host", "host unreachable", "network is unreachable", "connection refused", "link down"),
    "LINUX": ("kernel:", "systemd", "oom-killer", "no space left on device", "component=linux", "eth0"),
    "HAWK": ("tibco hawk", "component=hawk", "hawk alert"),
    "DEPLOYMENT": ("deployment failed", "deploy error", "undeploy", "configuration error"),
    "PERFORMANCE": ("thread pool", "thread exhausted", "high gc", "gc pause", "queue backlog", "slow response", "below normal"),
}


def classify_all_errors(text: str) -> list[str]:
    """Return all matching technical categories for a log event, ordered by specificity."""
    lower = text.lower()
    matched = [
        category
        for category, patterns in CATEGORY_PATTERNS.items()
        if any(pattern.lower() in lower for pattern in patterns)
    ]
    return matched if matched else ["UNKNOWN"]


def classify_error(text: str) -> str:
    """Return the primary technical category for a log event."""
    return classify_all_errors(text)[0]
