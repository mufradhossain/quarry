# Serper API Reference

## Endpoint

```
POST https://google.serper.dev/search
```

### Headers

| Header | Value |
|--------|-------|
| `X-API-KEY` | your_api_key |
| `Content-Type` | application/json |

## Request Body — All Parameters

| Parameter | Type | Description | Default |
|-----------|------|-------------|---------|
| `q` | string | Search query (**required**) | — |
| `gl` | string | Country code (`us`, `bd`, `gb`...) | `us` |
| `hl` | string | Language (`en`, `bn`...) | `en` |
| `num` | integer | Results to return (10 = 1 credit, 20+ = 2 credits) | `10` |
| `page` | integer | Page number for pagination | `1` |
| `tbs` | string | Time filter: `qdr:h` (hour), `qdr:d` (day), `qdr:w` (week), `qdr:m` (month), `qdr:y` (year) | none |
| `autocorrect` | boolean | Auto-correct spelling | `true` |

## Other Endpoints (each costs 1 credit)

| Endpoint | Use |
|----------|-----|
| `/search` | Web search |
| `/news` | News results |
| `/images` | Image results |
| `/videos` | Video results |
| `/places` | Maps/local results |
| `/scholar` | Google Scholar |
| `/shopping` | Shopping results |

## Python Example

```python
import requests, json

response = requests.post(
    "https://google.serper.dev/search",
    headers={"X-API-KEY": "your_key", "Content-Type": "application/json"},
    json={"q": "your query", "gl": "bd", "hl": "en", "num": 10}
)

results = response.json()
urls = [r["link"] for r in results["organic"]]
```

## Response Fields

```json
{
  "organic": [
    {
      "title": "...",
      "link": "...",
      "snippet": "...",
      "position": 1
    }
  ],
  "answerBox": {},
  "knowledgeGraph": {},
  "peopleAlsoAsk": []
}
```

## Integration Pattern (for deep research)

For a deep research agent you only need `POST /search`, pass the `q` and optionally `tbs` for recency filtering, grab the `organic[].link` array, feed each URL to Jina Reader for full-content extraction.
