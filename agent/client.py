"""Google Gen AI SDK client factory and connectivity health check."""
from __future__ import annotations

import logging
from typing import Any
from google import genai
from google.genai import errors, types

from config import effective_model_name, get_app_config, get_gemini_api_key

logger = logging.getLogger("tibco_ai_agent.client")


def get_gemini_client(timeout_ms: int | None = None) -> genai.Client:
    """Create a Google Gen AI SDK client using the latest GEMINI_API_KEY from .env."""
    api_key = get_gemini_api_key()
    if not api_key or api_key == "your_gemini_api_key_here":
        raise RuntimeError(
            "GEMINI_API_KEY is missing or placeholder. Copy .env.example to .env and set a valid Gemini API key."
        )
    effective_timeout = (
        int(timeout_ms)
        if timeout_ms is not None
        else int(get_app_config().llm.get("timeout_ms", 60000))
    )
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=effective_timeout),
    )


def test_gemini_connection() -> dict[str, Any]:
    """Send a lightweight generate_content request to verify Gemini Free Tier availability."""
    model = effective_model_name()
    try:
        client = get_gemini_client(timeout_ms=30000)
        response = client.models.generate_content(
            model=model,
            contents="Reply with OK",
        )
        content = (response.text or "").strip()
        logger.info("Gemini connection check succeeded for model=%s", model)
        return {
            "connected": True,
            "status": "Connected",
            "model": model,
            "reply": content,
        }
    except errors.APIError as exc:
        code = getattr(exc, "code", None)
        if code == 429:
            status = "Rate Limit / Free Tier Quota (HTTP 429)"
        elif code == 503:
            status = "Temporarily Unavailable / High Demand (HTTP 503)"
        elif code == 504:
            status = "Gateway / Deadline Timeout (HTTP 504)"
        elif code in (401, 403):
            status = f"Auth / Permission Failed (HTTP {code})"
        else:
            status = f"Gemini API Error ({code or 'unknown'})"
        logger.warning("Gemini connection check failed: %s (%s)", status, exc)
        return {"connected": False, "status": status, "model": model, "error": str(exc)}
    except Exception as exc:
        logger.warning("Gemini connection check error: %s: %s", type(exc).__name__, exc)
        return {"connected": False, "status": "Connection Failed", "model": model, "error": str(exc)}
