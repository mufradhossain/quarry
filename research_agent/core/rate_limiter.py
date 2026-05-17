"""Thread-safe per-API rate limiters."""

import logging
import threading
import time
from dataclasses import dataclass, field

from research_agent.core.tracer import trace, get_session

logger = logging.getLogger(__name__)


@dataclass
class RateLimiter:
    """Blocks with time.sleep if called too soon after the last request."""

    name: str
    min_interval: float  # seconds between requests
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _last_request: float = 0.0

    def acquire(self):
        """Block until min_interval has passed since the last request."""
        with self._lock:
            now = time.monotonic()
            wait = self.min_interval - (now - self._last_request)
            if wait > 0:
                trace("rate_limiter", "delay", tool=self.name, wait_ms=int(wait * 1000))
                logger.debug("Rate limiter: %s waiting %.0fms", self.name, wait * 1000)
                time.sleep(wait)
            self._last_request = time.monotonic()


# Per-tool rate limits (tool_name -> min_interval in seconds)
TOOL_LIMITS: dict[str, float] = {
    # Academic
    "arxiv_search": 3.0,                        # ~20 req/min soft limit
    "semantic_scholar_search": 2.5,              # 1 req/sec without key — increased to avoid 429s
    "semantic_scholar_paper": 2.5,
    "semantic_scholar_recommendations": 2.5,
    "pubmed_search": 0.33,                       # 3 req/sec without key
    "openalex_search": 0.1,                      # 10 req/sec
    "openalex_citations": 0.1,
    "crossref_search": 1.5,                      # Polite pool etiquette
    "unpaywall_lookup": 1.0,                     # Conservative
    "core_search": 6.0,                          # ~1000 req/day, burst tolerant
    "europe_pmc_search": 0.5,                    # 2 req/sec
    "papers_with_code_search": 0.5,              # 2 req/sec
    # Tavily
    "tavily_search": 1.0,
    "tavily_extract": 1.0,
    "tavily_crawl": 1.0,
    "tavily_map": 1.0,
    # Serper
    "serper_search": 1.0,
    "serper_news": 1.0,
    "serper_scholar": 1.0,
    # Jina
    "jina_extract": 2.0,
    "jina_crawl": 2.0,
    # Exa
    "exa_search": 1.0,
    "exa_find_similar": 1.0,
    "exa_answer": 1.0,
}


class RateLimiterRegistry:
    """Singleton registry of rate limiters per tool."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._limiters = {
                name: RateLimiter(name=name, min_interval=interval)
                for name, interval in TOOL_LIMITS.items()
            }
        return cls._instance

    def acquire(self, tool_name: str):
        """Block until the rate limit for this tool allows a request."""
        limiter = self._limiters.get(tool_name)
        if limiter:
            limiter.acquire()

    def get_stats(self) -> dict:
        """Return stats for monitoring."""
        return {
            name: {"min_interval": lim.min_interval, "last_request_ago": round(time.monotonic() - lim._last_request, 2)}
            for name, lim in self._limiters.items()
        }
