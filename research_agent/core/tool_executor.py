"""Parallel tool execution with concurrency limit, rate limiting, and write_file serialization."""

import asyncio
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

from research_agent.core.rate_limiter import RateLimiterRegistry
from research_agent.core.tracer import trace, get_session

logger = logging.getLogger(__name__)


# ── Search budget ───────────────────────────────────────────────────────────

SEARCH_TOOLS = {
    "serper_search", "serper_news", "serper_scholar",
    "exa_search", "exa_find_similar", "exa_answer",
    "jina_extract", "jina_crawl",
    "openalex_search", "openalex_citations",
    "semantic_scholar_search", "semantic_scholar_paper",
    "semantic_scholar_recommendations",
    "arxiv_search", "core_search", "crossref_search",
    "google_scholar_search", "pubmed_search",
    "unpaywall_lookup", "papers_with_code_search",
}


class SearchBudget:
    """Thread-safe counter that caps total search tool calls."""

    def __init__(self, limit: int):
        self.limit = limit
        self._count = 0
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self._count)

    @property
    def used(self) -> int:
        return self._count

    def try_consume(self) -> bool:
        """Attempt to consume one search slot. Returns False if budget exhausted."""
        with self._lock:
            if self._count >= self.limit:
                return False
            self._count += 1
            return True


# ── ToolResult ──────────────────────────────────────────────────────────────

@dataclass
class ToolResult:
    """Result of a single tool execution."""

    tool_call_id: str
    tool_name: str
    args: dict
    result: str
    duration_ms: int


class ToolExecutor:
    """Execute tool calls in parallel with rate limiting.

    - Semaphore limits concurrency (default 3)
    - write_file calls are serialized via a lock
    - Rate limiting is applied per-tool before execution
    - Optional SearchBudget caps total search tool calls
    """

    def __init__(self, max_parallel: int = 3, search_budget: SearchBudget | None = None):
        self._semaphore = asyncio.Semaphore(max_parallel)
        self._write_lock = asyncio.Lock()
        self._rate_limiter = RateLimiterRegistry()
        self.search_budget = search_budget
        self.total_calls = 0
        self.total_duration_ms = 0
        self.calls_by_tool: dict[str, int] = {}

    async def execute_parallel(
        self,
        tool_calls,
        session_id: str,
        step: int,
        tool_schemas: list,
        on_result: Callable[[ToolResult], None] | None = None,
    ) -> list[ToolResult]:
        """Execute multiple tool calls in parallel.

        Args:
            tool_calls: List of tool call objects from the LLM response.
            session_id: Current session ID.
            step: Current step number (for logging).
            tool_schemas: Tool schemas for arg coercion.
            on_result: Optional async callback invoked per completed tool.

        Returns:
            List of ToolResult in the same order as tool_calls.
        """
        # Import here to avoid circular import at module load time
        from research_agent.agent.agent import _coerce_args

        # Parse all tool calls upfront
        parsed: list[tuple[str, str, dict]] = []
        for tc in tool_calls:
            fn_name = tc.function.name
            try:
                fn_args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                fn_args = {}
            fn_args = _coerce_args(fn_name, fn_args, tool_schemas)
            parsed.append((tc.id, fn_name, fn_args))

        # Build execution tasks
        tasks = []
        for tc_id, fn_name, fn_args in parsed:
            tasks.append(
                self._run_one(tc_id, fn_name, fn_args, session_id, step, on_result)
            )

        results = await asyncio.gather(*tasks)
        return list(results)

    async def _run_one(
        self,
        tc_id: str,
        fn_name: str,
        fn_args: dict,
        session_id: str,
        step: int,
        on_result: Callable[[ToolResult], None] | None,
    ) -> ToolResult:
        """Run a single tool call with semaphore + rate limiting."""
        async with self._semaphore:
            # Serialize write_file calls
            if fn_name == "write_file":
                async with self._write_lock:
                    return await self._execute_and_notify(
                        tc_id, fn_name, fn_args, session_id, step, on_result,
                    )
            return await self._execute_and_notify(
                tc_id, fn_name, fn_args, session_id, step, on_result,
            )

    async def _execute_and_notify(
        self,
        tc_id: str,
        fn_name: str,
        fn_args: dict,
        session_id: str,
        step: int,
        on_result: Callable[[ToolResult], None] | None,
    ) -> ToolResult:
        """Execute tool in thread with rate limiting, build ToolResult."""
        # Check search budget before executing search tools
        if fn_name in SEARCH_TOOLS and self.search_budget:
            if not self.search_budget.try_consume():
                tr = ToolResult(
                    tool_call_id=tc_id,
                    tool_name=fn_name,
                    args=fn_args,
                    result=f"Search budget exhausted ({self.search_budget.limit} searches used). "
                           f"Synthesize findings from existing data.",
                    duration_ms=0,
                )
                if on_result:
                    await on_result(tr)
                return tr

        start_time = time.time()

        # Run in thread (rate limiter blocks the thread, not the event loop)
        result = await asyncio.to_thread(
            self._threaded_execute, fn_name, fn_args, session_id,
        )

        duration_ms = int((time.time() - start_time) * 1000)
        tr = ToolResult(
            tool_call_id=tc_id,
            tool_name=fn_name,
            args=fn_args,
            result=result,
            duration_ms=duration_ms,
        )

        if on_result:
            await on_result(tr)

        # Track stats
        self.total_calls += 1
        self.total_duration_ms += duration_ms
        self.calls_by_tool[fn_name] = self.calls_by_tool.get(fn_name, 0) + 1

        trace(
            "tool_executor", "tool_executed",
            tool=fn_name, duration_ms=duration_ms,
            result_chars=len(result),
            status="error" if result.startswith("Error") else "ok",
        )

        return tr

    def _threaded_execute(self, fn_name: str, fn_args: dict, session_id: str) -> str:
        """Execute tool in a thread, applying rate limiting first."""
        from research_agent.tools import execute as tool_execute

        self._rate_limiter.acquire(fn_name)  # blocks in thread, not event loop
        return tool_execute(fn_name, fn_args, session_id)
