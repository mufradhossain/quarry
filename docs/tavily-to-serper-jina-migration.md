# Tavily → Serper + Jina Replacement

## The Mapping

| Tavily tool | Replacement | Notes |
|-------------|-------------|-------|
| `tavily_search` | Serper `/search` | Direct 1:1 replacement |
| `tavily_search` (news) | Serper `/news` | Use `topic="news"` equivalent |
| `tavily_extract` | Jina Reader | Direct 1:1 replacement |
| `tavily_crawl` | Jina Reader loop | Call Jina on each URL |
| `tavily_map` | Serper `/search` + parse links | No perfect equivalent needed for research agents |

## Drop-in Python Wrappers

### 1. `serper_search` — replaces `tavily_search`

```python
import requests

SERPER_API_KEY = "your_key"

def serper_search(query: str, num: int = 10, news: bool = False, days: int = None) -> list[dict]:
    """
    Returns list of {title, url, snippet} dicts.
    - news=True for news results (replaces tavily topic="news")
    - days=7 for last 7 days (replaces tavily search_depth recency)
    """
    endpoint = "https://google.serper.dev/news" if news else "https://google.serper.dev/search"

    payload = {"q": query, "num": num}

    if days:
        # map days to serper tbs param
        if days <= 1: payload["tbs"] = "qdr:d"
        elif days <= 7: payload["tbs"] = "qdr:w"
        elif days <= 30: payload["tbs"] = "qdr:m"
        else: payload["tbs"] = "qdr:y"

    response = requests.post(
        endpoint,
        headers={"X-API-KEY": SERPER_API_KEY, "Content-Type": "application/json"},
        json=payload
    )
    response.raise_for_status()
    data = response.json()

    results = data.get("organic", data.get("news", []))
    return [
        {"title": r.get("title"), "url": r.get("link"), "snippet": r.get("snippet", "")}
        for r in results
    ]
```

### 2. `jina_extract` — replaces `tavily_extract`

```python
def jina_extract(url: str) -> str:
    """
    Returns clean markdown text from a URL.
    Replaces tavily_extract.
    """
    response = requests.get(
        f"https://r.jina.ai/{url}",
        headers={"Accept": "text/plain"}
    )
    response.raise_for_status()
    return response.text
```

### 3. `jina_crawl` — replaces `tavily_crawl`

```python
def jina_crawl(urls: list[str], max_pages: int = 5) -> list[dict]:
    """
    Extracts content from multiple URLs.
    Replaces tavily_crawl.
    """
    results = []
    for url in urls[:max_pages]:
        try:
            content = jina_extract(url)
            results.append({"url": url, "content": content})
        except Exception as e:
            results.append({"url": url, "content": "", "error": str(e)})
    return results
```

### 4. `search_and_extract` — the power combo (replaces `tavily_search` with `search_depth="advanced"`)

```python
def search_and_extract(query: str, num_results: int = 5) -> list[dict]:
    """
    Serper for URLs → Jina for content.
    This is the equivalent of tavily search_depth="advanced"
    which returns full page content, not just snippets.
    """
    search_results = serper_search(query, num=num_results)

    enriched = []
    for result in search_results:
        content = jina_extract(result["url"])
        enriched.append({
            "title": result["title"],
            "url": result["url"],
            "snippet": result["snippet"],
            "content": content          # full page text, LLM-ready
        })
    return enriched
```
