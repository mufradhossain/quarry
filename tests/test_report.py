"""Report-only test script.

Uses existing session data (raw_findings.json) to test the report writing phase.
No search API calls. Uses a separate model for report writing.
"""

import asyncio
import json
import logging
import re
import time
from pathlib import Path

import certifi
import httpx
from openai import OpenAI
from dotenv import load_dotenv

from research_agent.agent.agent import (
    ResearchAgent, OUTPUT_DIR, _coerce_args, _loosen_schemas,
)
from research_agent.agent.model_pool import ModelPool
from research_agent.agent.prompts import get_report_writing_prompt
from research_agent.api.sse import text_event, thinking_event, tool_call_event, tool_result_event
from research_agent.core.tool_executor import ToolExecutor, ToolResult
from research_agent.tools import get_tools

load_dotenv(Path(__file__).parent.parent / ".env")

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logger = logging.getLogger("test_report")

# ── Config ────────────────────────────────────────────────────────────────────

SESSION_ID = "2f49461a3126"  # Last session with all the data
REPORT_MODEL = "openai/gpt-oss-120b"  # Strong model for report writing
CHUNK_SIZE = 10  # Findings per refine chunk
MAX_TOKENS = 65536  # Groq max_tokens for this model


def load_findings(session_id: str) -> list[tuple[str, str]]:
    """Load findings from raw_findings.json."""
    path = OUTPUT_DIR / session_id / "raw_findings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return [(d["query"], d.get("findings", "")) for d in data]


def load_plan(session_id: str) -> str:
    """Load the research plan from the session DB or reconstruct."""
    # Reconstruct from the first findings round
    plan = (
        "Comprehensive research on climate vulnerability and resilience in coastal Bangladesh "
        "for a fundraising proposal. Cover: sea level rise, salinity intrusion, cyclone trends, "
        "adaptation interventions, government strategies, donor landscape, NGO actors, "
        "SDG alignment, fundraising angles, and impact metrics."
    )
    return plan


async def write_report_refine(
    session_id: str,
    all_findings: list[tuple[str, str]],
    plan: str,
):
    """Write report using refine strategy with a dedicated model."""

    # Set up the report-writing model
    base_url = os.getenv("BASE_URL", "http://localhost:11434/v1")
    api_key = os.getenv("API_KEY", "ollama")

    client_kwargs = {"base_url": base_url, "api_key": api_key}
    if "localhost" in base_url or "127.0.0.1" in base_url:
        client_kwargs["http_client"] = httpx.Client(verify=False)

    client = OpenAI(**client_kwargs)

    pool = ModelPool(client, [REPORT_MODEL], max_retries=5, base_delay=1.0)
    executor = ToolExecutor(max_parallel=3)

    write_tools = get_tools(phase="executing")
    write_api_tools = _loosen_schemas(write_tools)

    session_dir = OUTPUT_DIR / session_id
    tool_log_path = session_dir / "tool_log.jsonl"

    # Split into chunks
    chunks = [
        all_findings[i:i + CHUNK_SIZE]
        for i in range(0, len(all_findings), CHUNK_SIZE)
    ]

    print(f"Total findings: {len(all_findings)}")
    print(f"Chunks: {len(chunks)}")
    print(f"Model: {REPORT_MODEL}")
    print(f"Max output tokens: {MAX_TOKENS}")
    print()

    writing_prompt = get_report_writing_prompt(plan, "(findings provided per chunk)")

    report_written = False
    start_time = time.time()

    for chunk_idx, chunk in enumerate(chunks):
        chunk_text = "\n\n---\n\n".join(
            f"### Query: {query[:120]}\n{findings[:4000]}"
            for query, findings in chunk
        )

        report_path = session_dir / "report.md"
        current_draft = ""
        if report_path.exists():
            current_draft = report_path.read_text(encoding="utf-8")

        if chunk_idx == 0:
            user_msg = (
                "Write the INITIAL DRAFT of the research report based on these findings.\n\n"
                f"## Findings (Batch 1 of {len(chunks)})\n\n{chunk_text}\n\n"
                "Include: title, introduction, main sections with data and citations, "
                "data tables, and analysis. Do NOT write an executive summary or conclusions yet — "
                "those come in the final pass.\n"
                "Call write_file with filename 'report.md' to save. Write in FULL paragraphs, do NOT abbreviate."
            )
        else:
            # Truncate draft if getting long
            draft_for_prompt = current_draft
            if len(current_draft) > 50000:
                head = current_draft[:20000]
                tail = current_draft[-25000:]
                draft_for_prompt = f"{head}\n\n... (middle sections omitted) ...\n\n{tail}"

            user_msg = (
                "REFINE the existing report by incorporating these NEW findings.\n\n"
                f"## Current Report Draft\n\n{draft_for_prompt}\n\n"
                f"---\n\n## NEW Findings (Batch {chunk_idx + 1} of {len(chunks)})\n\n{chunk_text}\n\n"
                "Instructions:\n"
                "- Incorporate new data, facts, and citations into the EXISTING sections\n"
                "- Add NEW sections if the findings cover topics not yet in the report\n"
                "- Preserve ALL existing content and citations — only ADD\n"
                f"- This is batch {chunk_idx + 1} of {len(chunks)}. "
                f"{'More batches follow.' if chunk_idx < len(chunks) - 1 else 'This is the LAST batch.'}\n\n"
                "Call write_file with filename 'report.md' to save the refined report."
            )

        print(f"[{chunk_idx + 1}/{len(chunks)}] "
              f"{'Initial draft' if chunk_idx == 0 else f'Refining with batch {chunk_idx + 1}'} "
              f"({len(chunk)} findings, draft: {len(current_draft):,} chars)")

        messages = [
            {"role": "system", "content": writing_prompt},
            {"role": "user", "content": user_msg},
        ]

        for attempt in range(3):
            try:
                response = await pool.call(
                    messages=messages,
                    tools=write_api_tools,
                    tool_choice="auto",
                    max_tokens=MAX_TOKENS,
                )
            except Exception as e:
                error_msg = str(e)
                print(f"  ERROR: {error_msg[:200]}")
                if "tool_use_failed" in error_msg or "tool call validation" in error_msg:
                    messages.append({
                        "role": "user",
                        "content": "Previous tool call failed. Try again with simpler parameters.",
                    })
                    continue
                break

            choice = response.choices[0]
            msg = choice.message

            if msg.content:
                print(f"  Thinking: {msg.content[:200]}...")

            if not msg.tool_calls:
                # Fallback: save text output directly
                text_output = msg.content or ""
                if text_output and len(text_output) > len(current_draft) * 0.3:
                    report_path.parent.mkdir(parents=True, exist_ok=True)
                    report_path.write_text(text_output, encoding="utf-8")
                    report_written = True
                    print(f"  Saved via text fallback: {len(text_output):,} chars")
                    break
                messages.append({
                    "role": "user",
                    "content": (
                        "[SYSTEM] You MUST call write_file with filename 'report.md'. "
                        "Do not explain — just call write_file."
                    ),
                })
                continue

            # Process tool calls
            messages.append(msg)
            for tc in msg.tool_calls:
                try:
                    tc_args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    tc_args = {}
                _coerce_args(tc.function.name, tc_args, write_tools)

            tool_results = await executor.execute_parallel(
                tool_calls=msg.tool_calls,
                session_id=session_id,
                step=chunk_idx + 1,
                tool_schemas=write_tools,
            )

            for tr in tool_results:
                print(f"  Tool: {tr.tool_name} → {tr.result[:100]}")
                result_for_api = tr.result[:8000]

                if tr.tool_name == "write_file" and ("saved" in tr.result.lower() or "appended" in tr.result.lower()):
                    report_written = True

                # Log
                entry = {
                    "phase": "test_report_refine",
                    "chunk": chunk_idx + 1,
                    "tool": tr.tool_name,
                    "duration_ms": tr.duration_ms,
                }
                log_path = session_dir / "tool_log.jsonl"
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")

                messages.append({
                    "role": "tool",
                    "tool_call_id": tr.tool_call_id,
                    "content": result_for_api,
                })

            break

        # Report progress
        if report_path.exists():
            size = report_path.stat().st_size
            print(f"  Draft size: {size:,} bytes")

    # ── Final polish ──────────────────────────────────────────────────────
    if report_written:
        report_path = session_dir / "report.md"
        final_draft = report_path.read_text(encoding="utf-8")

        print(f"\nFinal polish: adding exec summary, conclusions, references...")
        print(f"  Current report: {len(final_draft):,} chars")

        draft_for_prompt = final_draft
        if len(final_draft) > 60000:
            head = final_draft[:25000]
            tail = final_draft[-30000:]
            draft_for_prompt = f"{head}\n\n... (middle sections omitted) ...\n\n{tail}"

        polish_messages = [
            {"role": "system", "content": (
                "You are a senior research editor. Add the final sections to this research report:\n"
                "1. Add an EXECUTIVE SUMMARY (400+ words) right after the title\n"
                "2. Add CONCLUSIONS & RECOMMENDATIONS at the end\n"
                "3. Add a REFERENCES section listing all source URLs\n"
                "4. Do NOT remove or shorten any existing content — only ADD\n"
                "Call write_file with filename 'report.md' to save."
            )},
            {"role": "user", "content": f"Here is the report to polish:\n\n{draft_for_prompt}"},
        ]

        for attempt in range(3):
            try:
                response = await pool.call(
                    messages=polish_messages,
                    tools=write_api_tools,
                    tool_choice="auto",
                    max_tokens=MAX_TOKENS,
                )
            except Exception as e:
                print(f"  Polish error: {str(e)[:150]}")
                break

            msg = response.choices[0].message
            if msg.content:
                print(f"  Thinking: {msg.content[:200]}...")

            if not msg.tool_calls:
                text_output = msg.content or ""
                if text_output and len(text_output) > 300:
                    polished = (
                        "# Climate Vulnerability and Resilience in Bangladesh\n\n"
                        "## Executive Summary\n\n"
                        + text_output
                        + "\n\n---\n\n"
                        + final_draft
                    )
                    report_path.write_text(polished, encoding="utf-8")
                    print(f"  Saved via text fallback (prepend)")
                break

            polish_messages.append(msg)
            for tc in msg.tool_calls:
                try:
                    tc_args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    tc_args = {}
                _coerce_args(tc.function.name, tc_args, write_tools)

            tool_results = await executor.execute_parallel(
                tool_calls=msg.tool_calls,
                session_id=session_id,
                step=999,
                tool_schemas=write_tools,
            )

            for tr in tool_results:
                print(f"  Tool: {tr.tool_name} → {tr.result[:100]}")
                polish_messages.append({
                    "role": "tool",
                    "tool_call_id": tr.tool_call_id,
                    "content": tr.result[:8000],
                })
            break

    elapsed = time.time() - start_time

    # ── Final stats ───────────────────────────────────────────────────────
    report_path = session_dir / "report.md"
    if report_path.exists():
        content = report_path.read_text(encoding="utf-8")
        urls = set(re.findall(r'https?://[^\s\)\]\"<>]+', content))
        size = report_path.stat().st_size
        print(f"\n{'='*60}")
        print(f"FINAL REPORT")
        print(f"{'='*60}")
        print(f"Size: {size:,} bytes")
        print(f"Unique URLs: {len(urls)}")
        print(f"Word count: ~{len(content.split()):,}")
        print(f"Elapsed: {elapsed:.0f}s ({elapsed/60:.1f} min)")
        print(f"Model: {REPORT_MODEL}")
        print(f"Saved to: {report_path}")
        print(f"{'='*60}")
    else:
        print("ERROR: report.md was not written!")


import os

if __name__ == "__main__":
    findings = load_findings(SESSION_ID)
    plan = load_plan(SESSION_ID)
    print(f"Loaded {len(findings)} findings from session {SESSION_ID}")
    asyncio.run(write_report_refine(SESSION_ID, findings, plan))
