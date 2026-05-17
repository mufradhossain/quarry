"""Exa tools: search, find_similar, answer."""

import logging
import os
import json
import time

from exa_py import Exa

from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)


_client = None

def _get_client():
    global _client
    if _client is None:
        _client = Exa(api_key=os.getenv("EXA_API_KEY"))
    return _client


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "exa_search",
            "description": "Semantic web search using Exa's neural search engine. Better than keyword search for finding relevant content by meaning. Supports categories like 'research paper', 'news', 'pdf', 'github'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "search_type": {
                        "type": "string",
                        "enum": ["auto", "neural", "keyword", "fast", "deep"],
                        "description": "Search mode: 'neural' for semantic, 'keyword' for exact, 'fast' for speed, 'deep' for thorough (default: auto)",
                    },
                    "category": {
                        "type": "string",
                        "enum": [
                            "company", "research paper", "news", "pdf", "github",
                            "personal site", "linkedin profile", "financial report",
                            "tweet", "movie", "song", "book",
                        ],
                        "description": "Filter results by content category",
                    },
                    "num_results": {
                        "type": "integer",
                        "description": "Number of results (default: 5, max: 100)",
                    },
                    "include_text": {
                        "type": "boolean",
                        "description": "Include full page text in results (default: true)",
                    },
                    "start_published_date": {
                        "type": "string",
                        "description": "ISO 8601 date, e.g. '2024-01-01T00:00:00.000Z'",
                    },
                    "end_published_date": {
                        "type": "string",
                        "description": "ISO 8601 date, e.g. '2025-12-31T00:00:00.000Z'",
                    },
                    "include_domains": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Only return results from these domains",
                    },
                    "exclude_domains": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Exclude results from these domains",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "exa_find_similar",
            "description": "Find pages semantically similar to a given URL. Useful for discovering related content, competitors, or follow-up sources.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "The seed URL to find similar pages for"},
                    "num_results": {
                        "type": "integer",
                        "description": "Number of similar pages to return (default: 5)",
                    },
                    "include_text": {
                        "type": "boolean",
                        "description": "Include full page text (default: true)",
                    },
                    "category": {
                        "type": "string",
                        "description": "Filter by category (e.g. 'research paper')",
                    },
                    "include_domains": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Only return results from these domains",
                    },
                    "exclude_domains": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Exclude results from these domains",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "exa_answer",
            "description": "Get a web-grounded answer to a question with source citations. Uses Exa's Answer API for cited, factual responses.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The question to answer"},
                },
                "required": ["query"],
            },
        },
    },
]


def execute(name: str, args: dict) -> str:
    client = _get_client()

    if name == "exa_search":
        kwargs = {
            "query": args["query"],
            "type": args.get("search_type", "auto"),
            "num_results": args.get("num_results", 5),
            "text": args.get("include_text", True),
        }
        if args.get("category"):
            kwargs["category"] = args["category"]
        if args.get("start_published_date"):
            kwargs["start_published_date"] = args["start_published_date"]
        if args.get("end_published_date"):
            kwargs["end_published_date"] = args["end_published_date"]
        if args.get("include_domains"):
            kwargs["include_domains"] = args["include_domains"]
        if args.get("exclude_domains"):
            kwargs["exclude_domains"] = args["exclude_domains"]

        start = time.monotonic()
        try:
            results = client.search_and_contents(**kwargs)
            output = []
            for r in results.results:
                entry = {"title": r.title, "url": r.url}
                if r.text:
                    entry["content"] = r.text[:2000]
                if r.published_date:
                    entry["published"] = r.published_date
                if r.author:
                    entry["author"] = r.author
                output.append(entry)
            trace("exa", "search", query=args["query"], duration_ms=int((time.monotonic()-start)*1000),
                  results=len(output), status="ok")
            return json.dumps(output, indent=2)
        except Exception as e:
            trace("exa", "search", query=args["query"], duration_ms=int((time.monotonic()-start)*1000),
                  status="error", error=str(e)[:200])
            raise

    elif name == "exa_find_similar":
        kwargs = {
            "url": args["url"],
            "num_results": args.get("num_results", 5),
            "text": args.get("include_text", True),
        }
        if args.get("category"):
            kwargs["category"] = args["category"]
        if args.get("include_domains"):
            kwargs["include_domains"] = args["include_domains"]
        if args.get("exclude_domains"):
            kwargs["exclude_domains"] = args["exclude_domains"]

        start = time.monotonic()
        try:
            results = client.find_similar_and_contents(**kwargs)
            output = []
            for r in results.results:
                entry = {"title": r.title, "url": r.url}
                if r.text:
                    entry["content"] = r.text[:2000]
                if r.published_date:
                    entry["published"] = r.published_date
                output.append(entry)
            trace("exa", "find_similar", url=args["url"], duration_ms=int((time.monotonic()-start)*1000),
                  results=len(output), status="ok")
            return json.dumps(output, indent=2)
        except Exception as e:
            trace("exa", "find_similar", url=args["url"], duration_ms=int((time.monotonic()-start)*1000),
                  status="error", error=str(e)[:200])
            raise

    elif name == "exa_answer":
        start = time.monotonic()
        try:
            result = client.answer(args["query"])
            output = {
                "answer": result.answer,
                "citations": [],
            }
            if hasattr(result, "citations") and result.citations:
                for c in result.citations:
                    cite = {"title": getattr(c, "title", ""), "url": getattr(c, "url", "")}
                    output["citations"].append(cite)
            trace("exa", "answer", query=args["query"], duration_ms=int((time.monotonic()-start)*1000),
                  citations=len(output["citations"]), status="ok")
            return json.dumps(output, indent=2)
        except Exception as e:
            trace("exa", "answer", query=args["query"], duration_ms=int((time.monotonic()-start)*1000),
                  status="error", error=str(e)[:200])
            raise

    return f"Unknown tool: {name}"
