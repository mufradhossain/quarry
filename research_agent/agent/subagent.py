"""Subagent classes for multi-agent research architecture.

Subagent  — fresh-context ReAct loop, search-only tools, returns condensed findings.
CitationAgent — single LLM call to validate/improve citations in a report.
"""

import asyncio
import copy
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from research_agent.agent.model_pool import ModelPool
from research_agent.agent.prompts import get_subagent_prompt, get_citation_prompt
from research_agent.api.sse import (
    SSEEvent, thinking_event, tool_call_event, tool_result_event,
    error_event, text_event, progress_event,
)
from research_agent.tools import get_tools, FILE_OUTPUT_TOOLS
from research_agent.core.tool_executor import ToolExecutor, SEARCH_TOOLS

logger = logging.getLogger(__name__)


# ── Tool-type sets for structured source extraction ───────────────────────────

_TAVILY_TOOLS = {"tavily_search", "tavily_extract", "tavily_crawl", "tavily_map"}
_SERPER_TOOLS = {"serper_search", "serper_news", "serper_scholar"}
_JINA_TOOLS = {"jina_extract", "jina_crawl"}
_EXA_TOOLS = {"exa_search", "exa_find_similar", "exa_answer"}
_ACADEMIC_TOOLS = {
    "openalex_search", "semantic_scholar_search", "arxiv_search",
    "core_search", "crossref_search", "google_scholar_search",
}


# ── SubagentResult ────────────────────────────────────────────────────────────

@dataclass
class SubagentResult:
    """Condensed result from a research subagent."""

    task: str
    findings: str                       # Condensed findings text
    sources: list[dict]                 # [{"title": ..., "url": ...}]
    tool_calls_made: int
    steps_used: int
    success: bool
    error: str | None = None


# ── Subagent ──────────────────────────────────────────────────────────────────

class Subagent:
    """Fresh-context research subagent.

    Runs a ReAct loop with search-only tools (no write_file/execute_python),
    collects source URLs, and returns condensed findings in a SubagentResult.
    """

    def __init__(
        self,
        task: str,
        agent_id: str,
        model_pool: ModelPool,
        tool_executor: ToolExecutor,
        event_queue: asyncio.Queue,
        max_steps: int = 12,
        output_dir: Path | None = None,
    ):
        self.task = task
        self.agent_id = agent_id
        self.model_pool = model_pool
        self.tool_executor = tool_executor
        self.event_queue = event_queue
        self.max_steps = max_steps
        self.output_dir = output_dir

    async def run(self, session_id: str) -> SubagentResult:
        """Execute the research task in a fresh ReAct loop."""
        # Import here to avoid circular import at module load time
        from research_agent.agent.agent import _coerce_args, _loosen_schemas
        from research_agent.tools import get_tools

        # Subagents get search + academic + utility + sandbox (for verification), but NOT file_output
        all_tools = get_tools(phase="executing")
        tools = [t for t in all_tools if t["function"]["name"] not in FILE_OUTPUT_TOOLS]
        api_tools = _loosen_schemas(tools) if tools else None

        system_prompt = get_subagent_prompt(self.task)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Research this topic now:\n\n{self.task}"},
        ]

        all_sources: list[dict] = []
        tool_calls_made = 0
        steps_used = 0
        findings = ""
        budget_exhausted_notified = False

        for step in range(self.max_steps):
            steps_used = step + 1
            await self._emit(progress_event(step + 1, self.max_steps))

            # Filter search tools if budget is exhausted
            budget = self.tool_executor.search_budget
            current_tools = api_tools
            if budget and budget.remaining <= 0:
                current_tools = [
                    t for t in api_tools
                    if t["function"]["name"] not in SEARCH_TOOLS
                ]
                if not budget_exhausted_notified and current_tools:
                    messages.append({
                        "role": "user",
                        "content": "[SYSTEM] Search budget exhausted. Stop searching. Synthesize your findings now using ### FINDINGS format.",
                    })
                    budget_exhausted_notified = True
                # If no tools left, force summary
                if not current_tools:
                    findings = await self._force_summary(messages, session_id) or ""
                    return SubagentResult(
                        task=self.task, findings=findings,
                        sources=all_sources, tool_calls_made=tool_calls_made,
                        steps_used=steps_used, success=bool(findings),
                    )

            try:
                response = await self.model_pool.call(
                    messages=messages,
                    tools=current_tools,
                    tool_choice="auto",
                    max_tokens=16384,
                )
            except Exception as e:
                error_msg = str(e)
                if "tool_use_failed" in error_msg or "tool call validation" in error_msg:
                    await self._emit(error_event(f"Transient error, retrying: {error_msg[:150]}"))
                    messages.append({
                        "role": "user",
                        "content": "The previous tool call failed due to a formatting error. Try again with simpler parameters.",
                    })
                    continue
                # Non-recoverable error — try to force a summary
                findings = await self._force_summary(messages, session_id)
                return SubagentResult(
                    task=self.task, findings=findings or error_msg,
                    sources=all_sources, tool_calls_made=tool_calls_made,
                    steps_used=steps_used, success=bool(findings),
                    error=error_msg[:500],
                )

            choice = response.choices[0]
            msg = choice.message

            # Emit thinking
            if msg.content:
                await self._emit(thinking_event(msg.content))

            # No tool calls → agent is done, extract findings
            if not msg.tool_calls:
                findings = msg.content or ""
                break

            # Process tool calls
            messages.append(msg)
            tool_calls_made += len(msg.tool_calls)

            # Execute tools in parallel
            tool_results = await self.tool_executor.execute_parallel(
                tool_calls=msg.tool_calls,
                session_id=session_id,
                step=step + 1,
                tool_schemas=tools,
            )

            for tr in tool_results:
                await self._emit(tool_call_event(step + 1, tr.tool_name, tr.args))
                await self._emit(tool_result_event(
                    step + 1, tr.tool_name, tr.result[:2000], tr.duration_ms,
                ))

                # Collect source URLs from search results
                self._extract_sources(tr, all_sources)

                # Save raw tool result to file + log
                self._save_tool_result(step + 1, tr)

                messages.append({
                    "role": "tool",
                    "tool_call_id": tr.tool_call_id,
                    "content": tr.result[:8000],
                })

        else:
            # Exhausted steps — force a final summary
            findings = await self._force_summary(messages, session_id) or ""

        return SubagentResult(
            task=self.task, findings=findings,
            sources=all_sources, tool_calls_made=tool_calls_made,
            steps_used=steps_used, success=bool(findings),
        )

    # ── Helpers ────────────────────────────────────────────────────────────────

    async def _emit(self, event: SSEEvent):
        """Push an SSE event to the shared queue with agent_id tag."""
        data = {**event.data, "agent_id": self.agent_id}
        await self.event_queue.put(SSEEvent(event=event.event, data=data))

    async def _force_summary(self, messages: list, session_id: str) -> str:
        """Make one tool-less LLM call to produce a summary."""
        messages.append({
            "role": "user",
            "content": (
                "[SYSTEM] You must stop searching now. Summarize your findings using "
                "the ### FINDINGS and ### SOURCES format. Do NOT make any more tool calls."
            ),
        })
        try:
            response = await self.model_pool.call(
                messages=messages, max_tokens=8192,
            )
            return response.choices[0].message.content or ""
        except Exception as e:
            logger.warning("Subagent %s force-summary failed: %s", self.agent_id, e)
            return ""

    def _extract_sources(self, tr, all_sources: list[dict]):
        """Extract structured sources from search tool results.

        Routes to format-specific helpers based on tool_name.
        Falls back to regex extraction if JSON parsing fails.
        """
        seen_urls = {s["url"] for s in all_sources}

        # Try structured extraction first
        new_sources: list[dict] = []
        try:
            data = json.loads(tr.result)
            if tr.tool_name in _TAVILY_TOOLS:
                new_sources = self._extract_tavily_sources(data)
            elif tr.tool_name in _SERPER_TOOLS:
                new_sources = self._extract_serper_sources(data)
            elif tr.tool_name in _JINA_TOOLS:
                new_sources = self._extract_jina_sources(data)
            elif tr.tool_name in _EXA_TOOLS:
                new_sources = self._extract_exa_sources(data)
            elif tr.tool_name in _ACADEMIC_TOOLS:
                new_sources = self._extract_academic_sources(data)
        except (json.JSONDecodeError, TypeError, KeyError):
            pass

        # Fallback to regex if structured extraction yielded nothing
        if not new_sources:
            new_sources = self._extract_regex_sources(tr.result)

        # Deduplicate by URL
        for src in new_sources:
            url = src.get("url", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                all_sources.append(src)

    # ── Format-specific extraction helpers ──────────────────────────────────

    @staticmethod
    def _extract_tavily_sources(data) -> list[dict]:
        """Extract sources from Tavily API response."""
        sources: list[dict] = []
        results = data.get("results", []) if isinstance(data, dict) else []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = item.get("url", "")
            if not url:
                continue
            sources.append({
                "title": item.get("title", "Source"),
                "url": url,
                "snippet": item.get("content", "")[:300],
            })
        return sources

    @staticmethod
    def _extract_serper_sources(data) -> list[dict]:
        """Extract sources from Serper API response."""
        sources: list[dict] = []
        results = data.get("results", []) if isinstance(data, dict) else []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = item.get("url", "")
            if not url:
                continue
            sources.append({
                "title": item.get("title", "Source"),
                "url": url,
                "snippet": item.get("snippet", "")[:300],
            })
        return sources

    @staticmethod
    def _extract_jina_sources(data) -> list[dict]:
        """Extract sources from Jina Reader response."""
        sources: list[dict] = []
        results = data.get("results", []) if isinstance(data, dict) else []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = item.get("url", "")
            if not url:
                continue
            content = item.get("content", "")
            sources.append({
                "title": "Source",
                "url": url,
                "snippet": content[:300] if content else "",
            })
        return sources

    @staticmethod
    def _extract_exa_sources(data) -> list[dict]:
        """Extract sources from Exa API response."""
        sources: list[dict] = []
        items = data if isinstance(data, list) else data.get("results", data.get("citations", []))
        for item in items:
            if not isinstance(item, dict):
                continue
            url = item.get("url", item.get("link", ""))
            if not url:
                continue
            sources.append({
                "title": item.get("title", "Source"),
                "url": url,
                "author": item.get("author", ""),
                "published": item.get("publishedDate", ""),
            })
        return sources

    @staticmethod
    def _extract_academic_sources(data) -> list[dict]:
        """Extract sources from academic API responses (OpenAlex, Semantic Scholar, etc.)."""
        sources: list[dict] = []
        items = data if isinstance(data, list) else data.get("results", [])
        for item in items:
            if not isinstance(item, dict):
                continue
            # Try common URL fields
            url = (
                item.get("url", "")
                or item.get("id", "")
                or item.get("paper_url", "")
            )
            # Handle DOI-based URLs
            doi = item.get("doi", "")
            if doi and not doi.startswith("http"):
                doi = f"https://doi.org/{doi}"
            if not url and doi:
                url = doi

            # Handle PDF links
            pdf = item.get("pdf", "")
            if not url and pdf:
                url = pdf

            if not url:
                continue

            # Extract authors
            authors_raw = item.get("authors", [])
            if isinstance(authors_raw, list):
                author_names = []
                for a in authors_raw:
                    if isinstance(a, dict):
                        author_names.append(a.get("name", ""))
                    elif isinstance(a, str):
                        author_names.append(a)
                authors_str = ", ".join(a for a in author_names if a)
            else:
                authors_str = str(authors_raw)

            sources.append({
                "title": item.get("title", "Source"),
                "url": url,
                "doi": doi.replace("https://doi.org/", "") if doi else "",
                "authors": authors_str,
                "year": item.get("year", item.get("publication_year", "")),
            })
        return sources

    @staticmethod
    def _extract_regex_sources(result_text: str) -> list[dict]:
        """Fallback: extract sources by regex-scanning for URLs."""
        urls = re.findall(r'https?://[^\s)<>\"]+', result_text)
        sources: list[dict] = []
        for url in urls:
            url = url.rstrip(".,;:)")
            sources.append({"title": "Source", "url": url})
        return sources

    def _save_tool_result(self, step: int, tr):
        """Save raw tool result to a JSON file and append entry to tool_log.jsonl."""
        if not self.output_dir:
            return

        try:
            results_dir = self.output_dir / "tool_results"
            results_dir.mkdir(parents=True, exist_ok=True)

            # Sanitize tool name for filename
            safe_tool = re.sub(r'[^\w]', '_', tr.tool_name)
            filename = f"{self.agent_id}_step-{step}_{safe_tool}.json"

            record = {
                "agent_id": self.agent_id,
                "step": step,
                "tool": tr.tool_name,
                "args": tr.args,
                "result": tr.result,
                "duration_ms": tr.duration_ms,
                "timestamp": time.time(),
            }

            # Save individual result file
            (results_dir / filename).write_text(
                json.dumps(record, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            # Append to tool_log.jsonl (lightweight entry pointing to file)
            log_path = self.output_dir / "tool_log.jsonl"
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "agent_id": self.agent_id,
                    "step": step,
                    "tool": tr.tool_name,
                    "args_summary": str(tr.args)[:200],
                    "duration_ms": tr.duration_ms,
                    "result_file": f"tool_results/{filename}",
                }, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("Failed to save tool result for %s: %s", self.agent_id, e)


# ── CitationAgent ─────────────────────────────────────────────────────────────

class CitationAgent:
    """Validates and improves citations in a research report.

    Uses groq_call with gpt-oss-120b for strongest citation matching.
    No longer depends on model_pool.
    """

    async def validate_citations(
        self, report_content: str, sources: list[dict],
    ) -> str:
        """Validate and improve citations in the report.

        Returns the improved report text, or the original if the call fails.
        """
        from research_agent.dag.groq_client import groq_call
        from research_agent.dag.registry import AgentRole

        system_prompt = get_citation_prompt(report_content, sources)

        try:
            result = await groq_call(
                role=AgentRole.WRITER,
                messages=[{"role": "user", "content": system_prompt}],
                max_tokens=32768,
            )
            improved = _strip_thinking(result)
            # Sanity check — if the response is much shorter, it's probably not a full report
            if len(improved) < len(report_content) * 0.5:
                logger.warning(
                    "Citation agent returned suspiciously short result (%d vs %d chars). "
                    "Keeping original report.",
                    len(improved), len(report_content),
                )
                return report_content
            return improved
        except Exception as e:
            logger.warning("Citation validation failed: %s", e)
            return report_content


def _strip_thinking(text: str) -> str:
    """Remove model chain-of-thought blocks that leaked into output.

    Handles: <think...</think, <thinking...</thinking, and plain-text
    reasoning blocks (paragraphs before the first markdown heading).
    """
    # Strip XML-style think/thinking blocks
    import re as _re
    text = _re.sub(r'<think(?:ing)?>.*?</think(?:ing)?>', '', text, flags=_re.DOTALL | _re.IGNORECASE)
    text = _re.sub(r'<think(?:ing)?>.*', '', text, flags=_re.DOTALL | _re.IGNORECASE)

    # If the output starts with plain paragraphs before the first # heading,
    # the model likely dumped its reasoning. Strip everything before the first heading.
    lines = text.split('\n')
    first_heading = None
    for i, line in enumerate(lines):
        if line.strip().startswith('#'):
            first_heading = i
            break
    if first_heading is not None and first_heading > 0:
        # Check that the text before the heading looks like reasoning (no # headers)
        preamble = '\n'.join(lines[:first_heading]).strip()
        # If preamble is substantial (>200 chars), it's probably leaked thinking
        if len(preamble) > 200:
            text = '\n'.join(lines[first_heading:])

    return text.strip()
