"""End-to-end test: multi-agent research on 'Moss on Cityscapes' funding topic."""

import asyncio
import json
import time
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from research_agent.agent.agent import ResearchAgent, OUTPUT_DIR
from research_agent.core.db import init_db, create_session, get_session, update_session_state
from research_agent.api.sse import SSEEvent


PLAN = """## Research Plan: Moss on Cityscapes — Funding & Investment Landscape

### Phase 1: Market Overview & Industry Context
- Search for the current state of "moss on cityscapes" or "moss walls" or "moss art" market
- Find market size, growth rate, and key trends in biophilic urban design
- Identify major companies and startups in this space (e.g., Moss Walls, Breathe Living, Verdacity)
- Search for any reports on the green infrastructure / living walls market

### Phase 2: Funding Landscape & Investment Activity
- Search for venture capital and angel investments in moss/green wall companies
- Find any IPOs, acquisitions, or major funding rounds in this space
- Search for government grants and programs supporting urban greening / biophilic design
- Look for crowdfunding campaigns related to moss products

### Phase 3: Cost-Benefit Analysis & Financial Viability
- Research installation costs for moss walls vs traditional green walls
- Find data on maintenance costs, lifespan, and ROI
- Search for studies on economic benefits of urban moss (air quality, building insulation, property value)
- Identify revenue models (B2B, B2C, subscription maintenance)
"""


async def main():
    await init_db()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Create session
    session_id = "test-moss-001"
    try:
        await create_session(session_id, title="Moss on Cityscapes Funding Test")
    except Exception:
        print(f"Session {session_id} already exists, reusing.")

    session = await get_session(session_id)
    print(f"Session: {session_id}")
    print(f"State: {session['state']}")
    print()

    # Reset to executing state
    await update_session_state(session_id, "executing", PLAN)
    print(f"Plan loaded ({len(PLAN)} chars)")
    print()

    # Run research
    agent = ResearchAgent()
    start = time.time()
    event_count = 0
    tool_calls = 0
    search_calls = 0
    subagent_events = 0
    file_events = 0
    errors = []
    SEARCH_TOOLS = {"tavily_search", "tavily_research", "exa_search", "exa_find_similar",
                    "openalex_search", "semantic_scholar_search", "arxiv_search",
                    "pubmed_search", "core_search", "crossref_search", "papers_with_code_search"}

    print("=" * 60)
    print("STARTING MULTI-AGENT RESEARCH")
    print("=" * 60)

    async for event in agent.execute_research(session_id, plan=PLAN):
        event_count += 1
        evt = event.event
        data = event.data

        if evt == "state_change":
            print(f"\n[STATE] {data['from']} -> {data['to']}")

        elif evt == "text":
            msg = data.get("content", "")
            # Truncate long messages for display
            if len(msg) > 200:
                msg = msg[:200] + "..."
            print(f"[TEXT] {msg}")

        elif evt == "progress":
            step = data.get("step", "?")
            max_s = data.get("max_steps", "?")
            agent_id = data.get("agent_id", "lead")
            if step == 1 or step == max_s:
                print(f"[PROGRESS] {agent_id}: step {step}/{max_s}")

        elif evt == "thinking":
            content = data.get("content", "")
            agent_id = data.get("agent_id", "lead")
            if content and len(content) > 20:
                snippet = content[:150].replace("\n", " ")
                print(f"[THINK:{agent_id}] {snippet}...")

        elif evt == "tool_call":
            tool_calls += 1
            tool_name = data.get("tool", "?")
            agent_id = data.get("agent_id", "lead")
            if tool_name in SEARCH_TOOLS:
                search_calls += 1
            print(f"[TOOL_CALL:{agent_id}] {tool_name}")

        elif evt == "tool_result":
            tool_name = data.get("tool", "?")
            result = data.get("result", "")
            duration = data.get("duration_ms", 0)
            snippet = result[:100].replace("\n", " ") if result else ""
            print(f"[TOOL_RESULT] {tool_name} ({duration}ms): {snippet}...")

        elif evt == "file_created":
            file_events += 1
            fname = data.get("filename", "?")
            fsize = data.get("size", 0)
            print(f"[FILE CREATED] {fname} ({fsize:,} bytes)")

        elif evt == "error":
            errors.append(data.get("message", ""))
            print(f"[ERROR] {data.get('message', '')[:200]}")

        elif evt == "done":
            print(f"\n[DONE] {data.get('summary', '')}")

    elapsed = time.time() - start

    # Print summary
    print()
    print("=" * 60)
    print("RESEARCH COMPLETE")
    print("=" * 60)
    print(f"Total time: {elapsed:.1f}s ({elapsed/60:.1f} min)")
    print(f"Total events: {event_count}")
    print(f"Tool calls: {tool_calls}")
    print(f"Search calls: {search_calls}")
    print(f"Files created: {file_events}")
    print(f"Errors: {len(errors)}")

    # Check output files
    session_dir = OUTPUT_DIR / session_id
    print(f"\nOutput directory: {session_dir}")
    if session_dir.exists():
        for f in sorted(session_dir.iterdir()):
            if f.is_file():
                size = f.stat().st_size
                print(f"  {f.name}: {size:,} bytes")

                # Show first few lines of report
                if f.name == "report.md":
                    content = f.read_text(encoding="utf-8")
                    lines = content.split("\n")[:30]
                    print(f"\n  --- report.md (first 30 lines) ---")
                    for line in lines:
                        print(f"  | {line}")
                    print(f"  --- ({len(content):,} chars total) ---\n")
    else:
        print("  (no output directory)")

    # Print stats
    stats = agent.model_pool.get_stats()
    total_prompt = stats.get("total_prompt_tokens", 0)
    total_completion = stats.get("total_completion_tokens", 0)
    print(f"\nToken usage:")
    print(f"  Prompt: {total_prompt:,}")
    print(f"  Completion: {total_completion:,}")
    print(f"  Total: {total_prompt + total_completion:,}")
    print(f"  Tool stats: {agent.tool_executor.calls_by_tool}")

    # Count unique source URLs from report
    report_path = OUTPUT_DIR / session_id / "report.md"
    if report_path.exists():
        import re
        report_text = report_path.read_text(encoding="utf-8")
        urls = set(re.findall(r'https?://[^\s)<>"\]]+', report_text))
        print(f"\nUnique source URLs in report: {len(urls)}")


if __name__ == "__main__":
    asyncio.run(main())
