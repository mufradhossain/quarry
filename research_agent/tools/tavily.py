"""Tavily tools: search, extract, crawl, map."""

import os
import json

from tavily import TavilyClient


_client = None

def _get_client():
    global _client
    if _client is None:
        _client = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
    return _client


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "tavily_search",
            "description": "Search the web using Tavily. Returns results with titles, URLs, and content snippets. Use for general web research.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "search_depth": {
                        "type": "string",
                        "enum": ["basic", "advanced"],
                        "description": "'basic' for fast results, 'advanced' for deeper content extraction (default: basic)",
                    },
                    "topic": {
                        "type": "string",
                        "enum": ["general", "news"],
                        "description": "'general' for web search, 'news' for recent news (default: general)",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Number of results to return, max 50 (default: 5)",
                    },
                    "include_answer": {
                        "type": "boolean",
                        "description": "If true, includes an AI-synthesized direct answer (default: true)",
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
            "name": "tavily_extract",
            "description": "Extract clean content from one or more URLs. Returns LLM-ready text stripped of ads and boilerplate.",
            "parameters": {
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of URLs to extract content from",
                    },
                    "extract_depth": {
                        "type": "string",
                        "enum": ["basic", "advanced"],
                        "description": "'basic' or 'advanced' extraction (default: basic)",
                    },
                },
                "required": ["urls"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tavily_crawl",
            "description": "Crawl a website starting from a URL. Discovers and extracts content from multiple pages recursively.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Starting URL to crawl"},
                    "max_depth": {"type": "integer", "description": "Maximum crawl depth (default: 1)"},
                    "max_breadth": {"type": "integer", "description": "Max links to follow per page (default: 20)"},
                    "limit": {"type": "integer", "description": "Max pages to crawl (default: 10)"},
                    "query": {"type": "string", "description": "Optional query to guide which pages are relevant"},
                    "extract_depth": {
                        "type": "string",
                        "enum": ["basic", "advanced"],
                        "description": "Extraction depth per page (default: basic)",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tavily_map",
            "description": "Discover all URLs/pages on a website. Returns a sitemap without extracting content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Root URL to map"},
                    "max_depth": {"type": "integer", "description": "Maximum depth to explore (default: 1)"},
                    "max_breadth": {"type": "integer", "description": "Max links per page (default: 20)"},
                    "limit": {"type": "integer", "description": "Max URLs to return (default: 50)"},
                    "query": {"type": "string", "description": "Optional query to filter relevant pages"},
                },
                "required": ["url"],
            },
        },
    },
]


def execute(name: str, args: dict) -> str:
    client = _get_client()

    if name == "tavily_search":
        kwargs = {
            "query": args["query"],
            "search_depth": args.get("search_depth", "basic"),
            "topic": args.get("topic", "general"),
            "max_results": args.get("max_results", 5),
            "include_answer": args.get("include_answer", True),
        }
        if args.get("include_domains"):
            kwargs["include_domains"] = args["include_domains"]
        if args.get("exclude_domains"):
            kwargs["exclude_domains"] = args["exclude_domains"]

        result = client.search(**kwargs)
        return json.dumps(result, indent=2)

    elif name == "tavily_extract":
        result = client.extract(
            urls=args["urls"],
            extract_depth=args.get("extract_depth", "basic"),
        )
        return json.dumps(result, indent=2)

    elif name == "tavily_crawl":
        result = client.crawl(
            url=args["url"],
            max_depth=args.get("max_depth", 1),
            max_breadth=args.get("max_breadth", 20),
            limit=args.get("limit", 10),
            query=args.get("query"),
            extract_depth=args.get("extract_depth", "basic"),
        )
        return json.dumps(result, indent=2)

    elif name == "tavily_map":
        result = client.map(
            url=args["url"],
            max_depth=args.get("max_depth", 1),
            max_breadth=args.get("max_breadth", 20),
            limit=args.get("limit", 50),
            query=args.get("query"),
        )
        return json.dumps(result, indent=2)

    return f"Unknown tool: {name}"
