"""Read-only TIBCO EMS connection configuration and reachability test.

This module does NOT execute any write, purge, or administrative commands on EMS.
Live EMS runtime metrics require client-approved host, port, TLS settings, and
a least-privilege read-only service account.
"""
from __future__ import annotations

import socket
import ssl
from typing import Any

from pydantic import BaseModel, Field

from config import EMS_HOST, EMS_PORT, EMS_TLS_ENABLED, EMS_TRUSTSTORE_PATH, EMS_USERNAME


class EMSConnectionConfig(BaseModel):
    host: str = Field(default=EMS_HOST)
    port: int = Field(default=EMS_PORT, ge=1, le=65535)
    username: str = Field(default=EMS_USERNAME)
    password: str = Field(default="", repr=False)
    tls_enabled: bool = Field(default=EMS_TLS_ENABLED)
    truststore_path: str = Field(default=EMS_TRUSTSTORE_PATH)
    ft_standby_host: str = Field(default="")
    read_only: bool = True


class EMSConnectionNotConfigured(RuntimeError):
    pass


def get_ems_status() -> dict[str, Any]:
    if not EMS_HOST:
        raise EMSConnectionNotConfigured(
            "EMS live connection is not configured. Set EMS_HOST and EMS_PORT after receiving "
            "client-approved read-only connection details."
        )
    return test_ems_connection(EMSConnectionConfig())


def test_ems_connection(config: EMSConnectionConfig | None = None) -> dict[str, Any]:
    """Perform a non-destructive TCP (and optional TLS) reachability check against EMS.

    Never claims success if host is missing or unreachable.
    """
    cfg = config or EMSConnectionConfig()
    if not cfg.host.strip():
        return {
            "status": "not_configured",
            "connected": False,
            "read_only": True,
            "message": "EMS host is not configured. Provide host, port, and read-only credentials to test.",
        }

    try:
        with socket.create_connection((cfg.host.strip(), cfg.port), timeout=5.0) as raw_sock:
            if cfg.tls_enabled:
                ctx = ssl.create_default_context()
                if cfg.truststore_path:
                    ctx.load_verify_locations(cafile=cfg.truststore_path)
                with ctx.wrap_socket(raw_sock, server_hostname=cfg.host.strip()) as tls_sock:
                    cipher = tls_sock.cipher()
                return {
                    "status": "tcp_tls_reachable",
                    "connected": True,
                    "read_only": True,
                    "host": cfg.host,
                    "port": cfg.port,
                    "tls_enabled": True,
                    "cipher": cipher[0] if cipher else None,
                    "note": "TCP/TLS socket reachable. Full EMS protocol authentication requires TIBCO EMS client libraries.",
                }
        return {
            "status": "tcp_reachable",
            "connected": True,
            "read_only": True,
            "host": cfg.host,
            "port": cfg.port,
            "tls_enabled": False,
            "note": "TCP port reachable. Full EMS protocol authentication requires TIBCO EMS client libraries.",
        }
    except (OSError, ssl.SSLError) as exc:
        return {
            "status": "unreachable",
            "connected": False,
            "read_only": True,
            "host": cfg.host,
            "port": cfg.port,
            "tls_enabled": cfg.tls_enabled,
            "message": f"EMS connection test failed: {type(exc).__name__}: {exc}",
        }
