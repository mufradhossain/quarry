"""One-shot research runner — executes a research plan and reports stats."""

import asyncio
import json
import logging
import os

# Force UTF-8 on Windows — prevents cp1252 errors with non-ASCII content
os.environ["PYTHONUTF8"] = "1"
import sys
import time
import traceback
import uuid

import research_agent.core.db as db
from research_agent.agent.agent import ResearchAgent, OUTPUT_DIR
from research_agent.api.sse import text_event

# Quiet down httpx
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(message)s",
)
logger = logging.getLogger("run_research")


async def main():
    await db.init_db()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # ── Session setup ──────────────────────────────────────────────────────
    session_id = uuid.uuid4().hex[:12]
    plan = (
        "Comprehensive research on climate vulnerability and resilience in coastal Bangladesh "
        "for a fundraising proposal. "
        "Cover: (1) sea level rise projections and current impact on Satkhira, Khulna, "
        "Bagerhat and other coastal districts — affected population numbers, land loss, "
        "displacement data, (2) salinity intrusion effects on agriculture (rice, shrimp farming) "
        "and drinking water availability — economic losses in USD, (3) cyclone frequency and "
        "intensity trends (Sidr, Aila, Amphan, Remal) — damage costs, death tolls, "
        "(4) existing adaptation interventions (cyclone shelters, mangrove restoration, "
        "floating agriculture, saline-resistant crops) and their cost-effectiveness per beneficiary, "
        "(5) government of Bangladesh climate strategies (NAP, Mujib Climate Prosperity Plan, "
        "Delta Plan 2100) and funding gaps, (6) major donor landscape — who funds climate "
        "resilience in Bangladesh (USAID, DFID/FCDO, Green Climate Fund, World Bank, ADB, "
        "GIZ, JICA) and their current commitments, (7) NGO/civil society actors (BRAC, "
        "CARITAS, WWF, Practical Action) and what they are doing on coastal resilience, "
        "(8) SDG alignment (SDG 13 Climate Action, SDG 1 No Poverty, SDG 2 Zero Hunger, "
        "SDG 6 Clean Water), (9) compelling fundraising angles — human stories, gender "
        "dimensions of climate displacement, youth and climate, livelihood impacts, "
        "(10) quantifiable impact metrics that donors want — cost per beneficiary, "
        "hectares restored, households with improved resilience, income increases."
    )

    session = await db.create_session(session_id, title="Climate Vulnerability Coastal Bangladesh")
    await db.update_session_state(session_id, "executing", plan)
    logger.info("Session %s created", session_id)

    # ── Run research ───────────────────────────────────────────────────────
    agent = ResearchAgent()

    # Reset stats
    for s in agent.model_pool._stats.values():
        s.request_count = 0
        s.error_count = 0
        s.prompt_tokens = 0
        s.completion_tokens = 0
    agent.tool_executor.total_calls = 0
    agent.tool_executor.total_duration_ms = 0
    agent.tool_executor.calls_by_tool = {}

    start_time = time.time()
    event_log = []
    search_count_events = []
    tool_call_count = 0
    tool_call_names = {}

    try:
        async for event in agent.execute_research(session_id, plan=plan):
            event_log.append(event)

            if event.event == "text":
                msg = event.data.get("text", "")
                if "searches" in msg.lower() and ("Round" in msg or "Catchup" in msg):
                    search_count_events.append(msg)
                print(f"[TEXT] {msg[:300]}", flush=True)
            elif event.event == "error":
                print(f"[ERROR] {event.data.get('text', '')[:300]}", flush=True)
            elif event.event == "state_change":
                print(f"[STATE] {event.data}", flush=True)
            elif event.event == "tool_call":
                tn = event.data.get("tool", "?")
                tool_call_count += 1
                tool_call_names[tn] = tool_call_names.get(tn, 0) + 1
                print(f"  TOOL: {tn}", flush=True)
            elif event.event == "done":
                print(f"[DONE] {event.data.get('text', '')}", flush=True)
    except Exception as e:
        print(f"\n[EXCEPTION during research] {e}", flush=True)
        traceback.print_exc()

    elapsed = time.time() - start_time

    # ── Collect stats ──────────────────────────────────────────────────────
    try:
        pool_stats = agent.model_pool.get_stats()
    except Exception:
        pool_stats = {"models": {}, "total_requests": 0, "total_errors": 0}

    tool_stats = {
        "total_calls": agent.tool_executor.total_calls,
        "total_duration_ms": agent.tool_executor.total_duration_ms,
        "calls_by_tool": dict(agent.tool_executor.calls_by_tool),
    }

    total_prompt = sum(s.get("prompt_tokens", 0) for s in pool_stats.get("models", {}).values())
    total_completion = sum(s.get("completion_tokens", 0) for s in pool_stats.get("models", {}).values())
    total_tokens = total_prompt + total_completion
    total_requests = pool_stats.get("total_requests", 0)
    total_errors = pool_stats.get("total_errors", 0)

    # Check if report was written
    report_path = OUTPUT_DIR / session_id / "report.md"
    report_exists = report_path.exists()
    report_size = report_path.stat().st_size if report_exists else 0

    # Count URLs in report
    report_urls = 0
    if report_exists:
        import re
        report_urls = len(set(re.findall(r'https?://[^\s\)\]\"<>]+', report_path.read_text(encoding='utf-8'))))

    # ── Print summary ──────────────────────────────────────────────────────
    print("\n" + "=" * 70, flush=True)
    print("RESEARCH COMPLETE — SUMMARY", flush=True)
    print("=" * 70, flush=True)
    print(f"Session ID:          {session_id}")
    print(f"Elapsed time:        {elapsed:.1f}s ({elapsed/60:.1f} min)")
    print(f"Report written:      {'YES' if report_exists else 'NO'} ({report_size:,} bytes, {report_urls} unique URLs)")
    print()
    print("-- Tool Call Stats (from SSE events) --")
    print(f"Total tool calls seen: {tool_call_count}")
    for k, v in sorted(tool_call_names.items(), key=lambda x: -x[1]):
        print(f"  {k}: {v}")
    print()
    print("-- Tool Executor Stats (from executor) --")
    print(f"Total tool calls:    {tool_stats['total_calls']}")
    print(f"  By tool:           {json.dumps(tool_stats['calls_by_tool'], indent=4)}")
    print(f"  Tool duration:     {tool_stats['total_duration_ms']/1000:.1f}s")
    print()
    print("-- Round-by-round --")
    for e in search_count_events:
        print(f"  {e}")
    print()
    print("-- Token Usage --")
    print(f"Total LLM requests:  {total_requests}")
    print(f"Total LLM errors:    {total_errors}")
    print(f"Prompt tokens:       {total_prompt:,}")
    print(f"Completion tokens:   {total_completion:,}")
    print(f"Total tokens:        {total_tokens:,}")
    print()
    for m, s in pool_stats.get("models", {}).items():
        print(f"  Model: {s.get('name', m)}")
        print(f"    Requests: {s.get('requests',0)}, Errors: {s.get('errors',0)}")
        print(f"    Prompt: {s.get('prompt_tokens',0):,}, Completion: {s.get('completion_tokens',0):,}")
    print()
    print("-- Cost Estimate --")
    qwen_cost = total_prompt * 0.29 / 1_000_000 + total_completion * 0.59 / 1_000_000
    print(f"  Provider:    Groq")
    print(f"  Model:       qwen/qwen3-32b")
    print(f"  Actual cost: ${qwen_cost:.4f} ($0.29/1M in, $0.59/1M out)")
    gpt4o_cost = total_prompt * 2.50 / 1_000_000 + total_completion * 10.00 / 1_000_000
    sonnet_cost = total_prompt * 3.00 / 1_000_000 + total_completion * 15.00 / 1_000_000
    print(f"  If GPT-4o:       ${gpt4o_cost:.4f}")
    print(f"  If Claude Sonnet: ${sonnet_cost:.4f}")
    print("=" * 70, flush=True)

    if report_exists:
        print(f"\nReport saved to: {report_path}")


if __name__ == "__main__":
    asyncio.run(main())
