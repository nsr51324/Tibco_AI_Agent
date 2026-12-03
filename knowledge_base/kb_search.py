"""Lightweight keyword search over approved Markdown/TXT runbooks and RCA documents."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from config import BASE_DIR, KNOWLEDGE_DIR

ALLOWED_KB_SUFFIXES = {".md", ".txt"}
RUNBOOKS_ROOT = (BASE_DIR / "data" / "runbooks").resolve()
_TRAVERSAL_RE = re.compile(r"(?:\.\.|[\\/]|^[A-Za-z]:)")


def _search_dir(
    root_dir: Path,
    query: str,
    limit: int = 5,
    exclude_names: set[str] | None = None,
    max_excerpt: int = 1200,
) -> dict[str, Any]:
    resolved_root = root_dir.resolve()
    if not resolved_root.exists() or not resolved_root.is_dir():
        return {"source": str(root_dir), "documents_loaded": 0, "matches": []}

    terms = [t for t in re.findall(r"[a-zA-Z0-9_-]{2,}", query.lower())]
    if not terms:
        return {"source": str(root_dir), "documents_loaded": 0, "matches": []}

    excluded = {n.lower() for n in (exclude_names or set())}
    files: list[Path] = []
    for p in sorted(resolved_root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in ALLOWED_KB_SUFFIXES:
            continue
        if p.name.lower() in excluded:
            continue
        try:
            resolved_file = p.resolve()
        except OSError:
            continue
        if not resolved_file.is_relative_to(resolved_root):
            continue
        files.append(resolved_file)

    scored_chunks: list[dict[str, Any]] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        sections = [sec.strip() for sec in re.split(r"\n{2,}", text) if sec.strip()]
        for idx, section in enumerate(sections, start=1):
            lower_sec = section.lower()
            score = sum(lower_sec.count(term) for term in terms)
            if score > 0:
                scored_chunks.append(
                    {
                        "document": path.name,
                        "section_index": idx,
                        "score": score,
                        "excerpt": section[:max_excerpt],
                    }
                )

    scored_chunks.sort(key=lambda item: item["score"], reverse=True)
    return {
        "source": str(root_dir),
        "documents_loaded": len(files),
        "query": query,
        "matches": scored_chunks[: max(1, min(limit, 20))],
    }


def list_knowledge_documents() -> list[dict[str, Any]]:
    """List loaded company runbooks, RCA reports, and technical guides."""
    if not KNOWLEDGE_DIR.exists() or not KNOWLEDGE_DIR.is_dir():
        return []
    docs: list[dict[str, Any]] = []
    for path in sorted(KNOWLEDGE_DIR.rglob("*")):
        if path.is_file() and path.suffix.lower() in ALLOWED_KB_SUFFIXES:
            docs.append(
                {
                    "filename": path.name,
                    "path": str(path),
                    "size_bytes": path.stat().st_size,
                }
            )
    return docs


def search_knowledge_base(query: str, limit: int = 5) -> dict[str, Any]:
    """Lightweight keyword search over local Markdown/TXT runbooks and RCA documents."""
    return _search_dir(KNOWLEDGE_DIR, query=query, limit=limit)


def search_runbooks(query: str, limit: int = 3) -> dict[str, Any]:
    """Read-only search strictly confined to data/runbooks (rejects path traversal)."""
    clean_query = (query or "").strip()
    if not clean_query:
        return {"error": "'query' is required for search_runbooks."}
    if _TRAVERSAL_RE.search(clean_query):
        return {"error": "Invalid query: path traversal characters are not allowed."}

    raw = _search_dir(
        RUNBOOKS_ROOT,
        query=clean_query,
        limit=max(1, min(int(limit), 10)),
        exclude_names={"readme.md"},
        max_excerpt=500,
    )
    matches = [
        {"document": m["document"], "excerpt": m["excerpt"]}
        for m in raw.get("matches", [])
    ]
    out: dict[str, Any] = {
        "source": "data/runbooks",
        "query": clean_query,
        "matched": len(matches),
        "matches": matches,
    }
    if not matches:
        out["note"] = "Not found in company runbooks (غير موجود في وثائق الشركة)."
    return out
