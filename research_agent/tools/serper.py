"""Serper tools: web search, news, scholar, places.

Drop-in replacement for tavily_search using the Serper API.
Requires SERPER_API_KEY in .env.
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
        _SESSION.headers.update({
            "X-API-KEY": os.getenv("SERPER_API_KEY", ""),
            "Content-Type": "application/json",
        })
    return _SESSION


def _call(endpoint: str, payload: dict) -> dict:
    session = _get_session()
    start = time.monotonic()
    try:
        resp = session.post(f"https://google.serper.dev{endpoint}", json=payload)
        resp.raise_for_status()
        data = resp.json()
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("serper", "api_call", endpoint=endpoint, duration_ms=duration_ms,
              query=payload.get("q", ""), status="ok")
        return data
    except Exception as e:
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("serper", "api_call", endpoint=endpoint, duration_ms=duration_ms,
              query=payload.get("q", ""), status="error", error=str(e)[:200])
        raise


def _normalise_results(data: dict, key: str = "organic") -> list[dict]:
    """Normalise organic/news/scholar results into a consistent shape."""
    items = data.get(key, [])
    out = []
    for r in items:
        out.append({
            "title": r.get("title", ""),
            "url": r.get("link", ""),
            "snippet": r.get("snippet", ""),
            "position": r.get("position"),
        })
    return out


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "serper_search",
            "description": (
                "Search the web using Google via Serper. Returns up to 10 results per call. "
                "Use 'page' parameter to get more results (page=1,2,3...). Each page costs 1 credit."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "num": {
                        "type": "integer",
                        "description": "Number of results per page (max 10). Default: 10",
                    },
                    "page": {
                        "type": "integer",
                        "description": "Page number for pagination (1, 2, 3...). Each page returns up to 10 results.",
                    },
                    "gl": {
                        "type": "string",
                        "description": "Country code: us, bd, gb, etc. Default: us",
                    },
                    "hl": {
                        "type": "string",
                        "description": "Language code: en, bn, etc. Default: en",
                    },
                    "days": {
                        "type": "integer",
                        "description": "Limit to last N days. 1=day, 7=week, 30=month, 365=year",
                    },
                    "autocorrect": {
                        "type": "boolean",
                        "description": "Auto-correct spelling. Default: true",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "serper_news",
            "description": (
                "Search Google News via Serper. Returns recent news articles with "
                "titles, URLs, and snippets. Replacement for tavily_search(topic='news')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "News search query"},
                    "num": {
                        "type": "integer",
                        "description": "Number of results. Default: 10",
                    },
                    "gl": {"type": "string", "description": "Country code. Default: us"},
                    "hl": {"type": "string", "description": "Language code. Default: en"},
                    "days": {
                        "type": "integer",
                        "description": "Limit to last N days.",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "serper_scholar",
            "description": (
                "Search Google Scholar via Serper. Returns academic papers with "
                "titles, URLs, snippets, and citation counts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Scholar search query"},
                    "num": {
                        "type": "integer",
                        "description": "Number of results. Default: 10",
                    },
                    "hl": {"type": "string", "description": "Language code. Default: en"},
                },
                "required": ["query"],
            },
        },
    },
]


def execute(name: str, args: dict) -> str:
    if name == "serper_search":
        payload = {"q": args["query"]}
        if "num" in args:
            payload["num"] = args["num"]
        if "page" in args:
            payload["page"] = args["page"]
        if "gl" in args:
            payload["gl"] = args["gl"]
        if "hl" in args:
            payload["hl"] = args["hl"]
        if args.get("autocorrect") is not None:
            payload["autocorrect"] = args["autocorrect"]
        if args.get("days"):
            d = args["days"]
            if d <= 1:
                payload["tbs"] = "qdr:d"
            elif d <= 7:
                payload["tbs"] = "qdr:w"
            elif d <= 30:
                payload["tbs"] = "qdr:m"
            else:
                payload["tbs"] = "qdr:y"

        data = _call("/search", payload)
        organic = _normalise_results(data, "organic")
        answer_box = data.get("answerBox", {})
        knowledge_graph = data.get("knowledgeGraph", {})
        people_also_ask = data.get("peopleAlsoAsk", [])

        return json.dumps({
            "results": organic,
            "answerBox": answer_box,
            "knowledgeGraph": knowledge_graph,
            "peopleAlsoAsk": people_also_ask,
        }, indent=2, ensure_ascii=False)

    elif name == "serper_news":
        payload = {"q": args["query"]}
        if "num" in args:
            payload["num"] = args["num"]
        if "gl" in args:
            payload["gl"] = args["gl"]
        if "hl" in args:
            payload["hl"] = args["hl"]
        if args.get("days"):
            d = args["days"]
            if d <= 1:
                payload["tbs"] = "qdr:d"
            elif d <= 7:
                payload["tbs"] = "qdr:w"
            elif d <= 30:
                payload["tbs"] = "qdr:m"
            else:
                payload["tbs"] = "qdr:y"

        data = _call("/news", payload)
        news = _normalise_results(data, "news")
        return json.dumps({"results": news}, indent=2, ensure_ascii=False)

    elif name == "serper_scholar":
        payload = {"q": args["query"]}
        if "num" in args:
            payload["num"] = args["num"]
        if "hl" in args:
            payload["hl"] = args["hl"]

        data = _call("/scholar", payload)
        papers = []
        for r in data.get("organic", []):
            papers.append({
                "title": r.get("title", ""),
                "url": r.get("link", ""),
                "snippet": r.get("snippet", ""),
                "citations": r.get("citations", 0),
                "year": r.get("year", ""),
                "authors": r.get("publication", ""),
            })
        return json.dumps({"results": papers}, indent=2, ensure_ascii=False)

    return f"Unknown tool: {name}"
