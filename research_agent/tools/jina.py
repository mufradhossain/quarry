"""Jina Reader tools: extract, crawl.

Drop-in replacement for tavily_extract and tavily_crawl.
Uses a locally-running Jina Reader container (default) or r.jina.ai.
Requires JINA_READER_URL env var (default: http://localhost:3000).
"""

import json
import logging
import os
import time

import requests

from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)

_SESSION = None


def _get_session():
    global _SESSION
    if _SESSION is None:
        _SESSION = requests.Session()
        _SESSION.headers.update({"Accept": "text/plain"})
    return _SESSION


def _reader_url() -> str:
    return os.getenv("JINA_READER_URL", "http://localhost:3000")


def _extract(url: str, respond_with: str = "markdown") -> dict:
    """Extract clean content from a single URL via Jina Reader."""
    session = _get_session()
    headers = dict(session.headers)
    if respond_with != "markdown":
        headers["x-respond-with"] = respond_with

    start = time.monotonic()
    try:
        resp = session.get(f"{_reader_url()}/{url}", headers=headers, timeout=60)
        resp.raise_for_status()
        content = resp.text
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("jina", "extract", url=url, duration_ms=duration_ms,
              char_count=len(content), status="ok")
        return {
            "url": url,
            "content": content,
            "char_count": len(content),
        }
    except Exception as e:
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("jina", "extract", url=url, duration_ms=duration_ms,
              status="error", error=str(e)[:200])
        raise


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "jina_extract",
            "description": (
                "Extract clean markdown content from one or more URLs using Jina Reader. "
                "Returns LLM-ready text stripped of ads, navigation, and boilerplate. "
                "Direct replacement for tavily_extract."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of URLs to extract content from",
                    },
                    "respond_with": {
                        "type": "string",
                        "enum": ["markdown", "text", "html"],
                        "description": "Output format (default: markdown)",
                    },
                },
                "required": ["urls"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "jina_crawl",
            "description": (
                "Crawl multiple URLs and extract their content using Jina Reader. "
                "Replacement for tavily_crawl — extract content from a list of URLs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of URLs to crawl",
                    },
                    "max_pages": {
                        "type": "integer",
                        "description": "Maximum pages to extract (default: 5)",
                    },
                },
                "required": ["urls"],
            },
        },
    },
]


def execute(name: str, args: dict) -> str:
    if name == "jina_extract":
        urls = args["urls"]
        respond_with = args.get("respond_with", "markdown")
        results = []
        for url in urls:
            try:
                results.append(_extract(url, respond_with))
            except Exception as e:
                results.append({"url": url, "content": "", "error": str(e)})
        return json.dumps({"results": results}, indent=2, ensure_ascii=False)

    elif name == "jina_crawl":
        urls = args["urls"]
        max_pages = args.get("max_pages", 5)
        results = []
        for url in urls[:max_pages]:
            try:
                results.append(_extract(url))
            except Exception as e:
                results.append({"url": url, "content": "", "error": str(e)})
        return json.dumps({"results": results}, indent=2, ensure_ascii=False)

    return f"Unknown tool: {name}"
