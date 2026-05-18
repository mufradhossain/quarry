"""
Research Agent v2 — Stateful 3-phase research system.

Phases: planning → execution → presentation
Supports FastAPI server mode and backward-compatible CLI mode.
"""

import asyncio
import copy
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import AsyncGenerator

import httpx
from openai import OpenAI

from research_agent.config import ResearchConfig, OUTPUT_DIR
from research_agent.core.db import (
    add_message, add_output, add_trace, create_session, delete_session,
    get_messages, get_session, get_traces, update_session_state,
)
from research_agent.agent.model_pool import ModelPool
from research_agent.agent.prompts import (
    get_prompt_for_state, build_execution_prompt,
    get_initial_queries_prompt, get_followup_queries_prompt,
    get_report_writing_prompt, get_report_polish_prompt,
)
from research_agent.api.sse import (
    SSEEvent, done_event, error_event, file_created_event, progress_event,
    state_change_event, text_event, thinking_event, tool_call_event, tool_result_event,
)
from research_agent.agent.subagent import Subagent, SubagentResult, CitationAgent
from research_agent.agent.synthesizer import SynthesizerAgent
from research_agent.agent.section_mapper import map_sections, get_section_findings, get_section_sources
from research_agent.core.tool_executor import ToolExecutor, ToolResult
from research_agent.core.tracer import trace, set_session

logger = logging.getLogger(__name__)


# ── Depth presets (module-level so test scripts can patch) ──────────────────

DEPTH_PRESETS = {
    "quick":   dict(target_searches=20,  max_rounds=3,  queries_per_round=3, subagent_max_steps=8),
    "regular": dict(target_searches=100, max_rounds=8,  queries_per_round=4, subagent_max_steps=15),
    "deep":    dict(target_searches=250, max_rounds=15, queries_per_round=5, subagent_max_steps=20),
}



# ── Schema helpers ────────────────────────────────────────────────────────────

def _coerce_args(tool_name, args, tool_schemas):
    """Coerce argument types to match schema (LLMs sometimes pass strings for ints/bools)."""
    for t in tool_schemas:
        if t["function"]["name"] == tool_name:
            props = t["function"].get("parameters", {}).get("properties", {})
            for key, schema in props.items():
                if key in args:
                    expected = schema.get("type")
                    if expected == "integer" and isinstance(args[key], str):
                        try:
                            args[key] = int(args[key])
                        except ValueError:
                            pass
                    elif expected == "boolean" and isinstance(args[key], str):
                        args[key] = args[key].lower() in ("true", "1", "yes")
                    elif expected == "number" and isinstance(args[key], str):
                        try:
                            args[key] = float(args[key])
                        except ValueError:
                            pass
            break
    return args


def _loosen_schemas(tools):
    """Make integer/number/boolean params accept strings too."""
    loosened = copy.deepcopy(tools)
    for tool in loosened:
        props = tool["function"].get("parameters", {}).get("properties", {})
        for key, schema in props.items():
            t = schema.get("type")
            if t in ("integer", "number"):
                schema["type"] = "string"
                desc = schema.get("description", "")
                if not desc.startswith("Number"):
                    schema["description"] = f"Number: {desc}"
            elif t == "boolean":
                schema["type"] = "string"
                desc = schema.get("description", "")
                schema["description"] = f"Boolean (true/false): {desc}"
    return loosened


# ── ResearchAgent ─────────────────────────────────────────────────────────────

class ResearchAgent:
    """Stateful research agent with 3-phase lifecycle.

    Phases:
        planning    → Agent asks clarifying questions, proposes research plan
        executing   → Agent follows plan autonomously, saves files
        presentation → Agent presents findings, answers follow-ups
    """

    def __init__(
        self,
        model: str = None,
        base_url: str = None,
        api_key: str = None,
        max_steps: int = None,
        config: ResearchConfig = None,
    ):
        self.config = config or ResearchConfig.from_env()

        url = base_url or self.config.base_url
        key = api_key or self.config.api_key

        client_kwargs = {"base_url": url, "api_key": key}
        if "localhost" in url or "127.0.0.1" in url:
            client_kwargs["http_client"] = httpx.Client(verify=False)

        self.client = OpenAI(**client_kwargs)
        self.max_steps = max_steps or self.config.max_steps

        # Model pool with retry logic (single model by default, supports multi-model)
        model_name = model or self.config.model
        self.model_pool = ModelPool(
            self.client, [model_name],
            max_retries=self.config.api_retry_attempts,
            base_delay=self.config.api_retry_base_delay,
        )

        # Separate model pool for report writing — always uses Groq with gpt-oss-120b
        # for best writing quality, regardless of the research model.
        groq_url = os.getenv("GROQ_BASE_URL", os.getenv("BASE_URL", "https://api.groq.com/openai/v1"))
        groq_key = os.getenv("GROQ_API_KEY", os.getenv("API_KEY", ""))
        groq_client = OpenAI(base_url=groq_url, api_key=groq_key)
        self.report_pool = ModelPool(
            groq_client, ["openai/gpt-oss-120b"],
            max_retries=self.config.api_retry_attempts,
            base_delay=self.config.api_retry_base_delay,
        )

        self.tool_executor = ToolExecutor(max_parallel=self.config.max_parallel_tools)

    # ── Public API ────────────────────────────────────────────────────────────

    async def chat(self, session_id: str, user_message: str, model: str = None) -> str:
        """Handle a user message in planning or presentation phase.

        Returns the assistant's text response.
        """
        from research_agent.tools import get_tools, execute as tool_execute

        session = await get_session(session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")

        state = session["state"]

        # If in executing state, reject chat
        if state == "executing":
            return "Research is currently executing. Please wait for it to complete."

        # If user sends message in presentation state, transition back to planning
        if state == "presentation":
            await update_session_state(session_id, "planning", session["plan"])
            state = "planning"

        # Save user message
        await add_message(session_id, "user", user_message)

        # Build phase-aware system prompt
        system_prompt = get_prompt_for_state(state, session_id, session["plan"])

        # Load conversation history
        db_messages = await get_messages(session_id)
        messages = [{"role": "system", "content": system_prompt}]
        for msg in db_messages:
            role = msg["role"]
            if role == "system":
                continue  # we already set system prompt
            entry = {"role": role, "content": msg["content"]}
            if msg.get("tool_call_id"):
                entry["role"] = "tool"
                entry["tool_call_id"] = msg["tool_call_id"]
            if msg.get("metadata"):
                meta = json.loads(msg["metadata"])
                if "tool_calls" in meta:
                    entry["tool_calls"] = meta["tool_calls"]
            messages.append(entry)

        # Get tools for this phase
        tools = get_tools(phase=state)
        api_tools = _loosen_schemas(tools) if tools else None

        # Run ReAct loop (limited steps for chat)
        answer = await self._chat_loop(
            session_id, messages, api_tools, tools,
            max_steps=15, state=state,
        )

        return answer

    async def execute_research(
        self, session_id: str, plan: str = None, model: str = None, max_steps: int = None,
        depth: str = "deep",
    ) -> AsyncGenerator[SSEEvent, None]:
        """Execute research plan using target-driven iterative deepening.

        Loops until config.target_searches is met or config.max_rounds is hit.
        Weak subagents (few searches) feed back as retry topics.
        Catchup phase fires extra subagents if still short after the main loop.
        """
        from research_agent.tools import get_tools, execute as tool_execute
        import dataclasses

        # Set trace session context so all child components log to this session
        set_session(session_id)

        session = await get_session(session_id)
        if not session:
            yield error_event(f"Session {session_id} not found")
            return

        # ── Depth-mode config override ─────────────────────────────────────────
        preset = DEPTH_PRESETS.get(depth, DEPTH_PRESETS["deep"])
        cfg = dataclasses.replace(self.config, **preset)

        yield text_event(
            f"Depth mode: {depth.upper()} — "
            f"target {cfg.target_searches} searches, "
            f"{cfg.max_rounds} rounds max, "
            f"{cfg.queries_per_round} queries/round"
        )

        # Update plan if provided
        if plan:
            await update_session_state(session_id, "executing", plan)
        else:
            plan = session["plan"]
            await update_session_state(session_id, "executing")

        yield state_change_event("planning", "executing")

        # ── Setup ──────────────────────────────────────────────────────────────
        event_queue: asyncio.Queue = asyncio.Queue()
        all_findings: list[tuple[str, str]] = []  # (query, findings_text)
        all_sources: list[dict] = []
        all_subagent_results: list[dict] = []  # Raw structured data per subagent
        total_searches = 0
        total_subagents = 0
        weak_topics: list[str] = []  # topics that need more depth
        past_queries: list[dict] = []  # deduplicate across rounds
        tool_log_path = OUTPUT_DIR / session_id / "tool_log.jsonl"

        await add_message(session_id, "user", "[Research execution started]")
        trace("agent", "research_start", session_id=session_id, depth=depth,
              plan_length=len(plan or ""), config={
                  "target_searches": cfg.target_searches,
                  "max_rounds": cfg.max_rounds,
                  "queries_per_round": cfg.queries_per_round,
                  "subagent_max_steps": cfg.subagent_max_steps,
              })

        # ── DAG execution branch (feature flag — decision #4) ────────────────
        # When use_dag=True, the DAG orchestrator handles the entire research
        # flow (planning → parallel research → critic → synthesis → report).
        # The original round-based loop below is skipped entirely.
        if cfg.use_dag:
            async for event in self._execute_dag_research(
                session_id=session_id,
                plan=plan,
                event_queue=event_queue,
            ):
                yield event
            return  # DAG handled everything — skip round-based loop below

        # ── Phase 1: Target-driven research loop ──────────────────────────────
        round_num = 0
        while total_searches < cfg.target_searches and round_num < cfg.max_rounds:
            round_num += 1

            yield text_event(
                f"\n{'='*60}\n"
                f"Research round {round_num}/{cfg.max_rounds} "
                f"({total_searches}/{cfg.target_searches} searches)\n"
                f"{'='*60}"
            )

            # ── Generate queries ───────────────────────────────────────────────
            if round_num == 1:
                prompt = get_initial_queries_prompt(plan, cfg.queries_per_round)
            else:
                findings_summary = self._build_findings_summary(all_findings)
                
                yield text_event("  Analyzing knowledge gaps against plan...")
                identified_gaps = await self._analyze_knowledge_gaps(plan, findings_summary)
                yield text_event(f"  Gaps identified: {identified_gaps[:100]}...")

                # Include weak topics as hints for the LLM
                weak_context = ""
                if weak_topics:
                    weak_context = (
                        "\n\n## Topics that need more depth\n"
                        + "\n".join(f"- {t}" for t in weak_topics[-6:])
                    )
                prompt = get_followup_queries_prompt(
                    plan, findings_summary + weak_context, identified_gaps,
                    round_num, cfg.max_rounds, cfg.queries_per_round,
                    past_queries=[q["query"] for q in past_queries] if round_num > 1 else None,
                )

            queries = await self._generate_queries(prompt)

            # Deduplicate against past queries
            if round_num > 1 and past_queries:
                original_count = len(queries)
                queries = self._deduplicate_queries(queries, past_queries)
                removed = original_count - len(queries)
                if removed:
                    yield text_event(f"  Removed {removed} duplicate queries")
            yield text_event(f"  Queries: {[q['query'] for q in queries]}")

            # ── Run subagents ──────────────────────────────────────────────────
            results = await self._run_subagent_batch(
                queries, session_id, event_queue, total_subagents,
                subagent_max_steps=cfg.subagent_max_steps,
            )

            # ── Accumulate + track weak subagents ──────────────────────────────
            round_searches = 0
            weak_this_round = 0
            round_findings: list[tuple[str, str]] = []  # Per-round findings
            for q_obj, result in zip(queries, results):
                query = q_obj["query"]
                total_searches += result.tool_calls_made
                round_searches += result.tool_calls_made
                total_subagents += 1
                all_sources.extend(result.sources)
                all_findings.append((query, result.findings or "(no findings)"))
                round_findings.append((query, result.findings or "(no findings)"))

                # Structured subagent result
                all_subagent_results.append({
                    "round": round_num,
                    "query": query,
                    "findings": result.findings or "",
                    "sources": result.sources,
                    "tool_calls_made": result.tool_calls_made,
                    "steps_used": result.steps_used,
                    "success": result.success,
                })

                # Append to tool log
                self._append_tool_log(tool_log_path, {
                    "round": round_num,
                    "query": query,
                    "tool_calls_made": result.tool_calls_made,
                    "steps_used": result.steps_used,
                    "success": result.success,
                })

                # Track weak subagents
                if result.tool_calls_made < cfg.min_searches_per_sa:
                    weak_this_round += 1
                    weak_topics.append(query)

            # Drain SSE events from subagents
            while not event_queue.empty():
                yield event_queue.get_nowait()

            # Save intermediate outputs after this round
            self._save_intermediate_outputs(
                OUTPUT_DIR / session_id, round_num, round_findings,
                all_subagent_results, all_sources,
            )

            yield text_event(
                f"  Round {round_num} done: {round_searches} searches, "
                f"{weak_this_round} weak. "
                f"Total: {total_searches}/{cfg.target_searches} searches, "
                f"{total_subagents} subagents."
            )

            past_queries.extend(queries)

        # ── Catchup: if still under target, fire extra subagents on weak topics ──
        if total_searches < cfg.target_searches and weak_topics:
            deficit = cfg.target_searches - total_searches
            # ~6-8 searches expected per subagent; spawn enough to cover deficit
            extra_count = min(max(1, deficit // 6), 6)  # cap at 6 extra

            # Pick most-recent weak topics
            extra_queries = [{"query": q, "domain_hint": "general"} for q in weak_topics[-extra_count:]]

            yield text_event(
                f"\n{'='*60}\n"
                f"Catchup: {deficit} searches short of target. "
                f"Spawning {len(extra_queries)} extra subagents on weak topics.\n"
                f"{'='*60}"
            )

            results = await self._run_subagent_batch(
                extra_queries, session_id, event_queue, total_subagents,
                subagent_max_steps=cfg.subagent_max_steps,
            )
            catchup_findings: list[tuple[str, str]] = []
            for q_obj, result in zip(extra_queries, results):
                query = q_obj["query"]
                total_searches += result.tool_calls_made
                total_subagents += 1
                all_sources.extend(result.sources)
                all_findings.append((query, result.findings or "(no findings)"))
                catchup_findings.append((query, result.findings or "(no findings)"))

                all_subagent_results.append({
                    "round": "catchup",
                    "query": query,
                    "findings": result.findings or "",
                    "sources": result.sources,
                    "tool_calls_made": result.tool_calls_made,
                    "steps_used": result.steps_used,
                    "success": result.success,
                })

                self._append_tool_log(tool_log_path, {
                    "round": "catchup",
                    "query": query,
                    "tool_calls_made": result.tool_calls_made,
                    "steps_used": result.steps_used,
                    "success": result.success,
                })

            while not event_queue.empty():
                yield event_queue.get_nowait()

            # Save intermediate outputs after catchup
            self._save_intermediate_outputs(
                OUTPUT_DIR / session_id, "catchup", catchup_findings,
                all_subagent_results, all_sources,
            )

            yield text_event(
                f"  Catchup done. Total: {total_searches}/{cfg.target_searches} searches, "
                f"{total_subagents} subagents."
            )

            past_queries.extend(extra_queries)

        # ── Phase 1.5: Adversarial Research Round ──────────────────────────────
        trace("agent", "phase_transition", phase="adversarial",
              total_searches=total_searches, total_subagents=total_subagents)
        yield text_event(
            f"\n{'='*60}\n"
            f"Phase 1.5: Adversarial Research (Challenging Consensus)\n"
            f"{'='*60}"
        )
        
        findings_summary = self._build_findings_summary(all_findings)
        adversarial_prompt = f"""You are a research 'Red Team' analyst. Review the findings below.
Identify the 3 most significant 'consensus' points or conclusions that have been reached.
Generate 3 highly targeted queries that specifically look for evidence that CONTRADICTS these conclusions,
or for dissenting expert opinions, or for alternative data that suggests a different trend.

## Findings Summary
{findings_summary}

## Output Format
Output ONLY a JSON array of objects with "query" and "domain_hint" string fields.
"""
        adv_queries = await self._generate_queries(adversarial_prompt)
        yield text_event(f"  Adversarial Queries: {[q['query'] for q in adv_queries]}")
        
        adv_results = await self._run_subagent_batch(
            adv_queries, session_id, event_queue, total_subagents,
            subagent_max_steps=cfg.subagent_max_steps,
        )
        for q_obj, result in zip(adv_queries, adv_results):
            query = q_obj["query"]
            total_searches += result.tool_calls_made
            total_subagents += 1
            all_sources.extend(result.sources)
            all_findings.append((f"[ADVERSARIAL] {query}", result.findings or "(no findings)"))
            
        while not event_queue.empty():
            yield event_queue.get_nowait()

        master_fact_sheet = ""

        # ── Phase 1.6: Thematic Synthesis ─────────────────────────────────────
        trace("agent", "phase_transition", phase="synthesis",
              total_searches=total_searches, findings_count=len(all_findings))
        yield text_event(
            f"\n{'='*60}\n"
            f"Phase 1.6: Thematic Synthesis (Master Fact Sheet)\n"
            f"{'='*60}"
        )
        synthesizer = SynthesizerAgent()
        master_fact_sheet = await synthesizer.synthesize(plan, all_findings)

        # Save synthesis
        synthesis_path = OUTPUT_DIR / session_id / "synthesis.md"
        synthesis_path.write_text(master_fact_sheet, encoding="utf-8")
        yield file_created_event("synthesis.md", len(master_fact_sheet))

        yield text_event("  Master Fact Sheet created. Ready for report writing.")
        trace("agent", "phase_transition", phase="outline_generation",
              total_searches=total_searches, total_subagents=total_subagents,
              findings_count=len(all_findings))
        yield text_event(
            f"\n{'='*60}\n"
            f"Phase 2.1: Generating Master Outline\n"
            f"{'='*60}"
        )

        from research_agent.agent.prompts import (
            get_outline_generation_prompt, get_section_writing_prompt, get_iterative_refinement_prompt
        )

        outline_prompt = get_outline_generation_prompt(plan, master_fact_sheet)
        outline_response = await self.report_pool.call(
            messages=[{"role": "user", "content": outline_prompt}],
            max_tokens=2048,
        )
        outline_content = outline_response.choices[0].message.content or ""
        
        # Parse outline JSON array
        outline_sections = []
        match = re.search(r'\[.*\]', outline_content, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group())
                if isinstance(parsed, list) and all(isinstance(s, str) for s in parsed):
                    outline_sections = parsed
            except json.JSONDecodeError:
                pass
        
        if not outline_sections:
            outline_sections = ["1. Executive Summary", "2. Introduction", "3. Main Findings", "4. Conclusions"]
            
        yield text_event(f"  Outline generated with {len(outline_sections)} sections.")

        # ── Phase 2.1b: Map Findings to Sections ─────────────────────────────
        trace("agent", "phase_transition", phase="section_mapping",
              sections=len(outline_sections), findings=len(all_findings),
              sources=len(all_sources))
        yield text_event(
            f"\n{'='*60}\n"
            f"Phase 2.1b: Mapping Findings to Report Sections\n"
            f"{'='*60}"
        )

        section_maps = await map_sections(outline_sections, all_findings, all_sources)
        # Index by section_index for quick lookup
        maps_by_section = {sm.section_index: sm for sm in section_maps}
        yield text_event(
            f"  Mapped {len(all_findings)} findings and {len(all_sources)} sources "
            f"across {len(outline_sections)} sections."
        )

        # ── Phase 2.2: Section-by-Section Drafting ──────────────────────────────
        trace("agent", "phase_transition", phase="section_drafting")
        yield text_event(
            f"\n{'='*60}\n"
            f"Phase 2.2: Drafting Report Sections\n"
            f"{'='*60}"
        )

        report_draft_parts = []
        total_sections = len(outline_sections)

        from research_agent.agent.subagent import _strip_thinking
        for idx, section in enumerate(outline_sections):
            yield text_event(f"  Drafting section {idx+1}/{total_sections}: {section}...")

            # Build section-specific context: master fact sheet overview + raw findings + sources
            sm = maps_by_section.get(idx)
            section_raw_findings = get_section_findings(sm, all_findings) if sm else ""
            section_sources = get_section_sources(sm, all_sources) if sm else ""

            # Combine: overview (fact sheet) + detailed raw findings + source list
            relevant_context = master_fact_sheet
            if section_raw_findings:
                relevant_context += (
                    "\n\n## Detailed Raw Findings for This Section\n"
                    + section_raw_findings
                )
            if section_sources:
                relevant_context += (
                    "\n\n## Sources for This Section (cite these inline)\n"
                    + section_sources
                )

            section_prompt = get_section_writing_prompt(
                plan=plan,
                outline=json.dumps(outline_sections, indent=2),
                section_title=section,
                relevant_findings=relevant_context
            )

            sec_response = await self.report_pool.call(
                messages=[{"role": "user", "content": section_prompt}],
                max_tokens=self.config.report_max_tokens,
            )
            sec_text = sec_response.choices[0].message.content or ""
            sec_text = _strip_thinking(sec_text)
            report_draft_parts.append(sec_text)
            
        full_draft = "\n\n".join(report_draft_parts)
        report_path = OUTPUT_DIR / session_id / "report.md"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(full_draft, encoding="utf-8")
        yield text_event(f"  V1 Draft complete: {len(full_draft):,} characters.")

        # ── Phase 2.3: Iterative Refinement (Finding-by-Finding) ────────────────
        trace("agent", "phase_transition", phase="iterative_refinement")
        yield text_event(
            f"\n{'='*60}\n"
            f"Phase 2.3: Iterative Refinement\n"
            f"{'='*60}"
        )
        
        chunk_size = 4
        finding_chunks = [
            all_findings[i:i + chunk_size]
            for i in range(0, len(all_findings), chunk_size)
        ]
        
        total_chunks = len(finding_chunks)
        refined_draft = full_draft
        
        for idx, chunk in enumerate(finding_chunks):
            yield text_event(f"  Reviewing findings chunk {idx+1}/{total_chunks} against draft...")
            
            chunk_text = "\n\n".join(
                f"### Query: {query}\n{findings}" for query, findings in chunk
            )
            
            refine_prompt = get_iterative_refinement_prompt(refined_draft, chunk_text)
            
            try:
                refine_response = await self.report_pool.call(
                    messages=[{"role": "user", "content": refine_prompt}],
                    max_tokens=self.config.report_max_tokens,
                )
                result_text = refine_response.choices[0].message.content or ""
                result_text = _strip_thinking(result_text)
                
                if "NO_CHANGES_NEEDED" not in result_text and len(result_text) > len(refined_draft) * 0.5:
                    refined_draft = result_text
                    yield text_event(f"    -> Draft updated (now {len(refined_draft):,} chars).")
                else:
                    yield text_event("    -> No significant changes needed.")
            except Exception as e:
                yield error_event(f"Refinement error: {str(e)[:150]}")
                
        # Save finalized draft
        report_path.write_text(refined_draft, encoding="utf-8")
        report_written = True
        files_written = {"report.md"}
        file_size = report_path.stat().st_size
        yield file_created_event("report.md", file_size)
        await add_output(session_id, "report.md", file_size, "text/markdown")
        
        yield text_event(f"  Iterative refinement complete. Final draft saved: {file_size:,} bytes")

        # ── Phase 2.5: Final Quality Audit ─────────────────────────────────────
        trace("agent", "phase_transition", phase="quality_audit",
              report_exists=report_written)
        report_path = OUTPUT_DIR / session_id / "report.md"
        if report_path.exists():
            yield text_event("\n" + "="*60 + "\nPerforming final quality audit...\n" + "="*60)
            report_content = report_path.read_text(encoding="utf-8")
            
            # Read synthesis again for audit
            synthesis_path = OUTPUT_DIR / session_id / "synthesis.md"
            master_findings = synthesis_path.read_text(encoding="utf-8") if synthesis_path.exists() else ""
            
            synthesizer = SynthesizerAgent()
            audit_results = await synthesizer.audit_report(report_content, master_findings)
            
            # Save audit
            audit_path = OUTPUT_DIR / session_id / "audit.json"
            audit_path.write_text(json.dumps(audit_results, indent=2), encoding="utf-8")
            
            score = audit_results.get("score", "N/A")
            yield text_event(f"  Audit complete. Quality Score: {score}/100")
            if audit_results.get("hallucinations"):
                yield text_event(f"  ⚠️ Warning: Possible hallucinations detected: {len(audit_results['hallucinations'])}")
            if audit_results.get("omissions"):
                yield text_event(f"  Note: {len(audit_results['omissions'])} critical findings may have been omitted.")

        # ── Phase 3: Citation Validation ───────────────────────────────────────
        trace("agent", "phase_transition", phase="citation_validation",
              sources_count=len(all_sources))
        report_path = OUTPUT_DIR / session_id / "report.md"
        if report_path.exists():
            yield text_event("Validating citations in report...")
            try:
                report_content = report_path.read_text(encoding="utf-8")
                # Deduplicate sources by URL
                seen_urls = set()
                unique_sources = []
                for s in all_sources:
                    if s["url"] not in seen_urls:
                        seen_urls.add(s["url"])
                        unique_sources.append(s)

                citation_agent = CitationAgent()
                improved_report = await citation_agent.validate_citations(
                    report_content, unique_sources,
                )
                report_path.write_text(improved_report, encoding="utf-8")
                yield text_event("Citation validation complete.")
            except Exception as e:
                logger.warning("Citation validation failed: %s", e)
                yield text_event("Citation validation skipped due to error.")

        # ── Phase 4: Transition to presentation ────────────────────────────────
        trace("agent", "phase_transition", phase="presentation",
              total_searches=total_searches, total_subagents=total_subagents,
              report_written=report_written, files=list(files_written))
        await update_session_state(session_id, "presentation")
        yield state_change_event("executing", "presentation")
        yield done_event("Research execution complete")

    # ── Internal ──────────────────────────────────────────────────────────────

    # ── Query generation ────────────────────────────────────────────────────

    async def _analyze_knowledge_gaps(self, plan: str, findings_summary: str) -> str:
        """Call LLM to identify knowledge gaps."""
        from research_agent.agent.prompts import get_gap_analysis_prompt
        prompt = get_gap_analysis_prompt(plan, findings_summary)
        start = time.monotonic()
        response = await self.model_pool.call(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1024,
        )
        content = response.choices[0].message.content or "No specific gaps identified."
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("agent", "analyze_gaps", duration_ms=duration_ms, raw_length=len(content))
        return content

    async def _generate_queries(self, prompt: str) -> list[dict]:
        """Call LLM to generate search queries. Returns parsed JSON list of objects."""
        start = time.monotonic()
        response = await self.model_pool.call(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=2048,
        )
        content = response.choices[0].message.content or ""
        queries = self._parse_json_queries(content)
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("agent", "generate_queries", duration_ms=duration_ms,
              queries_count=len(queries), raw_length=len(content))
        return queries or [{"query": "Research the topic thoroughly", "domain_hint": "general"}]

    @staticmethod
    def _parse_json_queries(content: str) -> list[dict]:
        """Extract JSON array of objects from LLM response."""
        match = re.search(r'\[.*\]', content, re.DOTALL)
        if not match:
            return []
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, list) and all(isinstance(q, dict) and "query" in q for q in parsed):
                return parsed[:8]  # cap at 8
            # Fallback if it returned strings instead of objects
            if isinstance(parsed, list) and all(isinstance(q, str) for q in parsed):
                return [{"query": q, "domain_hint": "general"} for q in parsed[:8]]
        except json.JSONDecodeError:
            pass
        return []

    @staticmethod
    def _deduplicate_queries(
        queries: list[dict], past_queries: list[dict], threshold: float = 0.7,
    ) -> list[dict]:
        """Filter out queries that are too similar to past queries (Jaccard)."""
        def _normalize(q: str) -> set[str]:
            cleaned = re.sub(r'[^\w\s]', '', q.lower())
            return set(cleaned.split())

        past_sets = [_normalize(q["query"]) for q in past_queries]
        filtered = []
        for q in queries:
            q_set = _normalize(q["query"])
            if not q_set:
                continue
            is_dup = False
            for p_set in past_sets:
                if not p_set:
                    continue
                intersection = len(q_set & p_set)
                union = len(q_set | p_set)
                if union > 0 and intersection / union > threshold:
                    is_dup = True
                    break
            if not is_dup:
                filtered.append(q)

        # Ensure at least one query survives
        if not filtered and queries:
            filtered = [queries[0]]

        return filtered

    # ── DAG-based research execution ────────────────────────────────────────

    async def _execute_dag_research(
        self,
        session_id: str,
        plan: str,
        event_queue: asyncio.Queue,
    ) -> AsyncGenerator[SSEEvent, None]:
        """Execute research using the DAG orchestrator (feature-flagged).

        This is a complete self-contained flow:
        1. Generate DAG from plan
        2. Run orchestrator (parallel researchers + critic)
        3. Synthesize findings
        4. Write report
        """
        from research_agent.dag import DAGOrchestrator, build_dag
        from research_agent.dag.registry import SEMAPHORES, AgentRole
        from research_agent.core.tool_executor import SearchBudget

        yield text_event("\n[DAG MODE] Generating research plan as DAG...")

        # Set search budget on the shared tool executor
        budget = SearchBudget(limit=self.config.target_searches)
        self.tool_executor.search_budget = budget

        # Step 1: Build the DAG from the plan text
        try:
            dag = await build_dag(topic=plan)
        except Exception as e:
            yield error_event(f"DAG planning failed: {e}")
            return

        yield text_event(
            f"  DAG created: {len(dag.nodes)} nodes, "
            f"{len(dag.root_nodes)} root nodes for parallel execution."
        )

        # Save DAG for debugging
        dag_path = OUTPUT_DIR / session_id / "dag.json"
        dag_path.parent.mkdir(parents=True, exist_ok=True)
        dag_path.write_text(dag.model_dump_json(indent=2), encoding="utf-8")
        yield file_created_event("dag.json", len(dag.model_dump_json()))

        # Step 2: Run the DAG orchestrator (non-blocking so events stream live)
        yield text_event("\n[DAG MODE] Executing research nodes...")

        orchestrator = DAGOrchestrator(
            model_pool=self.model_pool,
            tool_executor=self.tool_executor,
            event_queue=event_queue,
            output_dir=OUTPUT_DIR / session_id,
        )

        orch_task = asyncio.create_task(orchestrator.execute(dag, session_id))

        # Stream events while orchestrator runs
        while not orch_task.done():
            while not event_queue.empty():
                try:
                    yield event_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            await asyncio.sleep(0.3)

        results = orch_task.result()

        # Final drain
        while not event_queue.empty():
            try:
                yield event_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        # Step 3: Collect findings into format expected by synthesis
        all_findings: list[tuple[str, str]] = []
        all_sources: list[dict] = []

        for node_id, result in results.items():
            if result.analysis:
                a = result.analysis
                finding_text = a.summary
                if a.key_claims:
                    finding_text += "\n\nKey claims:\n" + "\n".join(f"- {c}" for c in a.key_claims)
                if a.sources:
                    finding_text += "\n\nSources:\n" + "\n".join(f"- {s}" for s in a.sources)
                    all_sources.extend({"url": s, "node": node_id} for s in a.sources)
                finding_text += f"\n\nConfidence: {a.confidence:.2f}"
                all_findings.append((result.node.question, finding_text))
            elif result.raw_findings:
                all_findings.append((result.node.question, result.raw_findings))

        # Save raw DAG results
        raw_results_path = OUTPUT_DIR / session_id / "dag_results.json"
        raw_results_path.write_text(
            json.dumps(
                {nid: r.model_dump() for nid, r in results.items()},
                indent=2, default=str,
            ),
            encoding="utf-8",
        )
        yield file_created_event("dag_results.json", raw_results_path.stat().st_size)

        # Summary stats
        done = sum(1 for r in results.values() if r.status == "done")
        failed = sum(1 for r in results.values() if r.status == "failed")
        retried = sum(1 for r in results.values() if r.retry_count > 0)
        avg_conf = (
            sum(r.analysis.confidence for r in results.values() if r.analysis)
            / max(1, sum(1 for r in results.values() if r.analysis))
        )

        yield text_event(
            f"\n[DAG MODE] Research complete: {done} done, {failed} failed, "
            f"{retried} retried. Avg confidence: {avg_conf:.2f}"
        )

        # Step 4: Synthesize + write report
        yield text_event("\n[DAG MODE] Synthesizing findings...")

        synthesizer = SynthesizerAgent()
        master_fact_sheet = await synthesizer.synthesize(plan, all_findings)

        synthesis_path = OUTPUT_DIR / session_id / "synthesis.md"
        synthesis_path.write_text(master_fact_sheet, encoding="utf-8")
        yield file_created_event("synthesis.md", len(master_fact_sheet))

        # Report writing — inline (same approach as existing Phase 2)
        yield text_event("\n[DAG MODE] Writing final report...")

        from research_agent.agent.prompts import (
            get_outline_generation_prompt, get_section_writing_prompt,
            get_iterative_refinement_prompt,
        )

        # Outline
        outline_prompt = get_outline_generation_prompt(plan, master_fact_sheet)
        outline_response = await self.report_pool.call(
            messages=[{"role": "user", "content": outline_prompt}],
            max_tokens=2048,
        )
        outline_content = outline_response.choices[0].message.content or ""
        outline_sections = []
        match = re.search(r'\[.*\]', outline_content, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group())
                if isinstance(parsed, list) and all(isinstance(s, str) for s in parsed):
                    outline_sections = parsed
            except json.JSONDecodeError:
                pass
        if not outline_sections:
            outline_sections = ["1. Executive Summary", "2. Introduction", "3. Main Findings", "4. Conclusions"]

        yield text_event(f"  Outline: {len(outline_sections)} sections.")

        # Section mapping — map findings to sections for focused writing
        yield text_event("  Mapping findings to sections...")
        section_maps = await map_sections(outline_sections, all_findings, all_sources)
        maps_by_section = {sm.section_index: sm for sm in section_maps}

        # Section drafting
        report_parts = []
        for idx, section in enumerate(outline_sections):
            yield text_event(f"  Drafting {idx+1}/{len(outline_sections)}: {section}...")

            sm = maps_by_section.get(idx)
            section_raw_findings = get_section_findings(sm, all_findings) if sm else ""
            section_sources = get_section_sources(sm, all_sources) if sm else ""

            relevant_context = master_fact_sheet
            if section_raw_findings:
                relevant_context += (
                    "\n\n## Detailed Raw Findings for This Section\n"
                    + section_raw_findings
                )
            if section_sources:
                relevant_context += (
                    "\n\n## Sources for This Section (cite these inline)\n"
                    + section_sources
                )

            section_prompt = get_section_writing_prompt(
                plan=plan,
                outline=json.dumps(outline_sections, indent=2),
                section_title=section,
                relevant_findings=relevant_context,
            )
            sec_resp = await self.report_pool.call(
                messages=[{"role": "user", "content": section_prompt}],
                max_tokens=self.config.report_max_tokens,
            )
            sec_text = sec_resp.choices[0].message.content or ""
            report_parts.append(sec_text)

        full_report = "\n\n".join(report_parts)
        report_path = OUTPUT_DIR / session_id / "report.md"
        report_path.write_text(full_report, encoding="utf-8")
        yield file_created_event("report.md", len(full_report))
        yield text_event(f"  Report written: {len(full_report):,} chars.")

        # ── DAG Phase: Quality Audit ──────────────────────────────────────────
        report_path = OUTPUT_DIR / session_id / "report.md"
        if report_path.exists():
            yield text_event("\n[DAG MODE] Performing quality audit...")
            report_content = report_path.read_text(encoding="utf-8")

            synthesis_path = OUTPUT_DIR / session_id / "synthesis.md"
            master_findings = synthesis_path.read_text(encoding="utf-8") if synthesis_path.exists() else ""

            synthesizer = SynthesizerAgent()
            audit_results = await synthesizer.audit_report(report_content, master_findings)

            audit_path = OUTPUT_DIR / session_id / "audit.json"
            audit_path.write_text(json.dumps(audit_results, indent=2), encoding="utf-8")

            score = audit_results.get("score", "N/A")
            yield text_event(f"  Audit complete. Quality Score: {score}/100")
            if audit_results.get("hallucinations"):
                yield text_event(f"  Warning: {len(audit_results['hallucinations'])} possible hallucinations")
            if audit_results.get("omissions"):
                yield text_event(f"  Note: {len(audit_results['omissions'])} critical findings may be omitted")

        # ── DAG Phase: Citation Validation ─────────────────────────────────────
        if report_path.exists():
            yield text_event("\n[DAG MODE] Validating citations...")
            try:
                report_content = report_path.read_text(encoding="utf-8")
                seen_urls = set()
                unique_sources = []
                for s in all_sources:
                    url = s.get("url", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        unique_sources.append(s)

                citation_agent = CitationAgent()
                improved_report = await citation_agent.validate_citations(
                    report_content, unique_sources,
                )
                report_path.write_text(improved_report, encoding="utf-8")
                yield text_event("  Citation validation complete.")
            except Exception as e:
                logger.warning("DAG citation validation failed: %s", e)
                yield text_event("  Citation validation skipped due to error.")

        # Transition to presentation
        await update_session_state(session_id, "presentation", plan)
        yield state_change_event("executing", "presentation")

    # ── Subagent batch execution ────────────────────────────────────────────

    async def _run_subagent_batch(
        self,
        queries: list[dict],
        session_id: str,
        event_queue: asyncio.Queue,
        sa_offset: int,
        subagent_max_steps: int = None,
    ) -> list[SubagentResult]:
        """Spawn subagents for all queries in parallel, return results."""
        steps = subagent_max_steps or self.config.subagent_max_steps
        trace("agent", "subagent_batch_start", count=len(queries),
              subagent_max_steps=steps, offset=sa_offset)
        start = time.monotonic()
        subagents = []
        for i, q_obj in enumerate(queries):
            query_str = q_obj.get("query", "")
            domain_hint = q_obj.get("domain_hint", "general")
            task_str = f"{query_str}\n\n[Focus Hint: Prioritize sources/tools relevant to the '{domain_hint}' domain.]"
            subagents.append(
                Subagent(
                    task=task_str,
                    agent_id=f"sa-{sa_offset + i}",
                    model_pool=self.model_pool,
                    tool_executor=self.tool_executor,
                    event_queue=event_queue,
                    max_steps=steps,
                    output_dir=OUTPUT_DIR / session_id,
                )
            )

        results = await asyncio.gather(
            *[sa.run(session_id) for sa in subagents],
            return_exceptions=True,
        )
        out: list[SubagentResult] = []
        for i, r in enumerate(results):
            q_str = queries[i].get("query", "")
            if isinstance(r, Exception):
                logger.error("Subagent failed: %s", r)
                trace("agent", "subagent_error", agent_id=f"sa-{sa_offset+i}",
                      error=str(r)[:200])
                out.append(SubagentResult(
                    task=q_str, findings="", sources=[],
                    tool_calls_made=0, steps_used=0, success=False,
                    error=str(r)[:500],
                ))
            else:
                trace("agent", "subagent_complete", agent_id=f"sa-{sa_offset+i}",
                      tool_calls=r.tool_calls_made, steps=r.steps_used,
                      findings_chars=len(r.findings), sources=len(r.sources),
                      success=r.success)
                out.append(r)
        duration_ms = int((time.monotonic() - start) * 1000)
        trace("agent", "subagent_batch_complete", count=len(queries),
              duration_ms=duration_ms, successful=sum(1 for r in out if r.success))
        return out

    # ── Findings summary ────────────────────────────────────────────────────

    @staticmethod
    def _build_findings_summary(all_findings: list[tuple[str, str]]) -> str:
        """Build a condensed summary of all findings for query generation."""
        sections = []
        for query, findings in all_findings:
            truncated = findings[:4000] if len(findings) > 4000 else findings
            sections.append(f"### Query: {query[:120]}\n{truncated}")
        return "\n\n---\n\n".join(sections)

    async def _summarize_findings_in_chunks(
        self, all_findings: list[tuple[str, str]],
    ) -> str:
        """Summarize findings in chunks that fit in context, then combine.

        Splits all findings into chunks of 10, asks the LLM to condense each
        chunk into 500-800 words preserving key data, then returns the combined
        condensed summary. This keeps the total token count well within context
        limits for the report-writing phase.
        """
        CHUNK_SIZE = 10
        chunks = [
            all_findings[i:i + CHUNK_SIZE]
            for i in range(0, len(all_findings), CHUNK_SIZE)
        ]

        summaries = await asyncio.gather(
            *[self._summarize_chunk(chunk, idx) for idx, chunk in enumerate(chunks)],
            return_exceptions=True,
        )

        combined = []
        for idx, summary in enumerate(summaries):
            if isinstance(summary, Exception):
                logger.warning("Chunk %d summarization failed: %s", idx, summary)
                # Fallback: use raw truncated findings
                for query, findings in chunks[idx]:
                    combined.append(f"### {query[:120]}\n{findings[:2000]}")
            else:
                combined.append(summary)

        return "\n\n---\n\n".join(combined)

    async def _summarize_chunk(
        self, chunk: list[tuple[str, str]], chunk_idx: int,
    ) -> str:
        """Condense one chunk of findings into a structured summary."""
        findings_text = "\n\n---\n\n".join(
            f"### Query: {query[:120]}\n{findings[:4000]}"
            for query, findings in chunk
        )

        prompt = (
            "Summarize the following research findings into a concise but "
            "information-dense brief. Preserve ALL specific data points: "
            "numbers, percentages, dollar amounts, dates, names, locations, "
            "and source URLs. Do not add any information not in the findings.\n\n"
            f"## Research Findings (Batch {chunk_idx + 1})\n\n{findings_text}\n\n"
            "## Output\nWrite a structured summary in 500-800 words. "
            "Use headings. Keep all source URLs as markdown links."
        )

        response = await self.model_pool.call(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=4096,
        )
        return response.choices[0].message.content or ""

    @staticmethod
    def _save_intermediate_outputs(
        session_dir: Path,
        round_label,
        round_findings: list[tuple[str, str]],
        all_subagent_results: list[dict],
        all_sources: list[dict],
    ):
        """Save intermediate outputs to session dir after each round.

        Writes:
          - findings_round_{label}.md  — this round's findings
          - raw_findings.json          — all accumulated subagent results
          - sources.json               — deduplicated source list
        """
        session_dir.mkdir(parents=True, exist_ok=True)

        # 1. Per-round findings markdown
        if round_findings:
            md_parts = [f"# Round {round_label} Findings\n"]
            for query, findings in round_findings:
                md_parts.append(f"## Query: {query}\n\n{findings}\n")
            round_path = session_dir / f"findings_round_{round_label}.md"
            round_path.write_text("\n".join(md_parts), encoding="utf-8")

        # 2. Raw findings JSON (all accumulated)
        raw_path = session_dir / "raw_findings.json"
        raw_path.write_text(
            json.dumps(all_subagent_results, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        # 3. Deduplicated sources JSON
        seen_urls = set()
        unique_sources = []
        for s in all_sources:
            url = s.get("url", "")
            if url not in seen_urls:
                seen_urls.add(url)
                unique_sources.append(s)
        sources_path = session_dir / "sources.json"
        sources_path.write_text(
            json.dumps(unique_sources, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    @staticmethod
    def _append_tool_log(log_path: Path, entry: dict):
        """Append one JSON line to tool_log.jsonl."""
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    async def _chat_loop(
        self, session_id, messages, api_tools, tools, max_steps=8, state="planning",
    ) -> str:
        """Run a ReAct loop for chat (planning/presentation phases)."""

        for step in range(max_steps):
            try:
                response = await self.model_pool.call(
                    messages=messages,
                    tools=api_tools,
                    tool_choice="auto",
                    max_tokens=2048,
                )
            except Exception as e:
                error_msg = str(e)
                if "tool_use_failed" in error_msg or "tool call validation" in error_msg:
                    messages.append({
                        "role": "user",
                        "content": "The previous tool call failed due to a formatting error. Try again with the same intent but simpler parameters.",
                    })
                    continue
                return f"API error: {error_msg}"

            choice = response.choices[0]
            msg = choice.message

            # No tool calls -> done
            if not msg.tool_calls:
                answer = msg.content or ""

                # Auto-detect finalized plan in planning phase
                if state == "planning" and "<<<PLAN_READY>>>" in answer:
                    plan_text = answer.split("<<<PLAN_READY>>>")[0].strip()
                    if plan_text:
                        await update_session_state(session_id, "planning", plan_text)
                        logger.info("Auto-saved finalized plan for session %s (%d chars)",
                                    session_id, len(plan_text))
                    # Strip the marker from the visible response
                    answer = answer.replace("<<<PLAN_READY>>>", "").strip()

                await add_message(session_id, "assistant", answer)
                return answer

            # Process tool calls
            messages.append(msg)

            tool_calls_data = []
            for tc in msg.tool_calls:
                tool_calls_data.append({
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                })
            await add_message(
                session_id, "assistant", msg.content or "",
                metadata=json.dumps({"tool_calls": tool_calls_data}),
            )

            # Execute tools in parallel
            tool_results: list[ToolResult] = await self.tool_executor.execute_parallel(
                tool_calls=msg.tool_calls,
                session_id=session_id,
                step=step + 1,
                tool_schemas=tools,
            )

            for tr in tool_results:
                messages.append({
                    "role": "tool",
                    "tool_call_id": tr.tool_call_id,
                    "content": tr.result[:8000],
                })

                await add_message(
                    session_id, "tool", tr.result[:8000],
                    tool_call_id=tr.tool_call_id,
                )

        return "Agent reached the maximum number of steps."
