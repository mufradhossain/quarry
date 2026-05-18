"""FastAPI server for Quarry."""

import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

import research_agent.core.db as db
from research_agent.agent.agent import ResearchAgent
from research_agent.config import OUTPUT_DIR
from research_agent.core.tracer import trace, set_session
from research_agent.api.models import (
    ChatRequest, ChatResponse, CreateSessionRequest, ErrorResponse, ExecuteRequest,
    MessageListResponse, OutputListResponse, PatchSessionRequest,
    SessionListResponse, SessionResponse, TraceListResponse,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="Quarry", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def trace_requests(request: Request, call_next):
    """Trace all API requests with timing."""
    start = time.monotonic()
    response = await call_next(request)
    duration_ms = int((time.monotonic() - start) * 1000)
    logger.debug(
        "%s %s -> %d (%dms)",
        request.method, request.url.path, response.status_code, duration_ms,
    )
    return response


# Serve static UI files
_FRONTEND_DIST = Path(__file__).parent.parent.parent / "frontend" / "dist"
if _FRONTEND_DIST.exists():
    app.mount("/static", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="static")
else:
    # Fallback to old static if React build doesn't exist
    _STATIC_DIR = Path(__file__).parent.parent.parent / "static"
    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

agent = ResearchAgent()


@app.get("/", include_in_schema=False)
async def root_redirect():
    """Redirect root to the UI."""
    # If React dist exists, redirect to its index.html, else fallback to ui.html
    if _FRONTEND_DIST.exists():
        return RedirectResponse(url="/static/index.html")
    return RedirectResponse(url="/static/ui.html")


# ── Startup / Shutdown ────────────────────────────────────────────────────────

@app.on_event("startup")
async def startup():
    await db.init_db()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ── Sessions ──────────────────────────────────────────────────────────────────

@app.post("/api/sessions", response_model=SessionResponse)
async def create_session_endpoint(req: CreateSessionRequest = None):
    """Create a new research session."""
    if req is None:
        req = CreateSessionRequest()
    session_id = uuid.uuid4().hex[:12]
    session = await db.create_session(session_id, title=req.title)
    trace("server", "session_created", session_id=session_id, title=req.title or "")
    return session


@app.get("/api/sessions", response_model=SessionListResponse)
async def list_sessions_endpoint():
    sessions = await db.list_sessions()
    return SessionListResponse(sessions=sessions)


@app.get("/api/sessions/{session_id}", response_model=SessionResponse)
async def get_session_endpoint(session_id: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@app.patch("/api/sessions/{session_id}", response_model=SessionResponse)
async def patch_session_endpoint(session_id: str, req: PatchSessionRequest):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    updates = {}
    if req.title is not None:
        updates["title"] = req.title
    if req.state is not None:
        updates["state"] = req.state
    if req.plan is not None:
        updates["plan"] = req.plan

    if updates:
        new_state = updates.get("state", session["state"])
        new_plan = updates.get("plan", session["plan"])
        if new_state != session["state"] or new_plan != session["plan"]:
            await db.update_session_state(session_id, new_state, new_plan)

    # Update title separately
    if "title" in updates:
        await db.update_session_title(session_id, updates["title"])

    return await db.get_session(session_id)


@app.delete("/api/sessions/{session_id}")
async def delete_session_endpoint(session_id: str):
    trace("server", "session_delete", session_id=session_id)
    # Delete output files
    session_dir = OUTPUT_DIR / session_id
    if session_dir.exists():
        import shutil
        shutil.rmtree(session_dir, ignore_errors=True)

    deleted = await db.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted"}


# ── Chat (planning / presentation) ───────────────────────────────────────────

@app.post("/api/sessions/{session_id}/chat", response_model=ChatResponse)
async def chat_endpoint(session_id: str, req: ChatRequest):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if session["state"] == "executing":
        raise HTTPException(status_code=409, detail="Session is currently executing")

    try:
        reply = await agent.chat(session_id, req.message, model=req.model)
        updated = await db.get_session(session_id)
        return {"reply": reply, "state": updated["state"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Execute (SSE stream) ─────────────────────────────────────────────────────

@app.post("/api/sessions/{session_id}/execute")
async def execute_endpoint(session_id: str, req: ExecuteRequest = None):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if req is None:
        req = ExecuteRequest()

    plan = req.plan or session["plan"]
    if not plan:
        raise HTTPException(status_code=400, detail="No research plan. Chat first to create a plan.")

    trace("server", "execute_start", session_id=session_id, depth=req.depth,
          plan_length=len(plan))

    async def event_generator():
        async for event in agent.execute_research(
            session_id, plan=plan, model=req.model, max_steps=req.max_steps,
            depth=req.depth,
        ):
            yield {
                "event": event.event,
                "data": json.dumps(event.data),
            }

    return EventSourceResponse(event_generator())


# ── Messages ──────────────────────────────────────────────────────────────────

@app.get("/api/sessions/{session_id}/messages", response_model=MessageListResponse)
async def get_messages_endpoint(session_id: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    messages = await db.get_messages(session_id)
    return MessageListResponse(messages=messages)


# ── Traces ────────────────────────────────────────────────────────────────────

@app.get("/api/sessions/{session_id}/traces", response_model=TraceListResponse)
async def get_traces_endpoint(session_id: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    traces = await db.get_traces(session_id)
    return TraceListResponse(traces=traces)


# ── Outputs ───────────────────────────────────────────────────────────────────

@app.get("/api/sessions/{session_id}/plan")
async def get_plan_endpoint(session_id: str):
    """Get the current research plan for a session.

    Returns the auto-saved plan if one was finalized during planning chat,
    or an empty plan if still in progress.
    """
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"plan": session.get("plan", ""), "state": session["state"]}


@app.post("/api/sessions/{session_id}/finalize-plan")
async def finalize_plan_endpoint(session_id: str):
    """Extract the research plan from the chat history and save it to the session.

    Useful when the planning conversation produced a plan but it wasn't
    auto-detected. Looks at the last assistant message and saves it as the plan.
    """
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    messages = await db.get_messages(session_id)
    # Find the last assistant message that looks like a plan
    plan_text = ""
    for msg in reversed(messages):
        if msg["role"] == "assistant" and msg["content"]:
            content = msg["content"]
            # Strip any <<<PLAN_READY>>> marker
            content = content.replace("<<<PLAN_READY>>>", "").strip()
            # Heuristic: if it's longer than 100 chars and has numbered items, it's likely a plan
            if len(content) > 100 and any(
                f"{i}." in content for i in range(1, 10)
            ):
                plan_text = content
                break

    if not plan_text:
        raise HTTPException(
            status_code=400,
            detail="No plan found in chat history. Chat with the agent first to create a plan.",
        )

    await db.update_session_state(session_id, session["state"], plan_text)
    trace("server", "plan_finalized", session_id=session_id, plan_length=len(plan_text))
    return {"status": "saved", "plan_length": len(plan_text), "plan_preview": plan_text[:200]}


@app.get("/api/sessions/{session_id}/outputs", response_model=OutputListResponse)
async def get_outputs_endpoint(session_id: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Try DB first, but fall back to filesystem scan if empty
    outputs = await db.get_outputs(session_id)
    if not outputs:
        session_dir = OUTPUT_DIR / session_id
        if session_dir.exists():
            for fpath in sorted(session_dir.iterdir()):
                if fpath.is_file() and not fpath.name.startswith("."):
                    outputs.append({
                        "id": hash(fpath.name) & 0xFFFFFFFF,
                        "session_id": session_id,
                        "filename": fpath.name,
                        "file_size": fpath.stat().st_size,
                        "file_type": _guess_media_type(fpath.name),
                        "created_at": datetime.utcfromtimestamp(fpath.stat().st_mtime).isoformat(),
                    })
    return OutputListResponse(outputs=outputs)


@app.get("/api/sessions/{session_id}/outputs/{filename}")
async def download_output_endpoint(session_id: str, filename: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Sanitize filename
    filename = os.path.basename(filename)
    filepath = OUTPUT_DIR / session_id / filename
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="File not found")

    return FileResponse(
        filepath,
        filename=filename,
        media_type=_guess_media_type(filename),
    )


def _guess_media_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {
        ".md": "text/markdown",
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".json": "application/json",
        ".html": "text/html",
        ".py": "text/x-python",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".pdf": "application/pdf",
    }.get(ext, "application/octet-stream")


# ── Session-scoped Events (past execution replay) ───────────────────────────

_TOOL_DISPLAY = {
    "serper_search": "Web search",
    "serper_news": "News search",
    "exa_search": "Web search",
    "exa_find_similar": "Similar content",
    "tavily_search": "Web search",
    "openalex_search": "Academic search",
    "semantic_scholar_search": "Academic search",
    "crossref_search": "Academic search",
    "papers_with_code_search": "Paper search",
    "unpaywall_lookup": "DOI lookup",
    "scrape_url": "Scrape URL",
    "read_url": "Read URL",
    "arxiv_search": "arXiv search",
    "pubmed_search": "PubMed search",
}


@app.get("/api/sessions/{session_id}/events")
async def get_session_events(session_id: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    log_path = OUTPUT_DIR / session_id / "tool_log.jsonl"
    if not log_path.exists():
        return {"events": [], "total": 0}

    events = []
    with open(log_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue

            tool = entry.get("tool", "unknown")
            args_str = entry.get("args_summary", "")
            duration_ms = entry.get("duration_ms") or 0

            # Extract query from args_summary string
            query = ""
            m = re.search(r"'query':\s*'([^']*)'", args_str)
            if not m:
                m = re.search(r'"query":\s*"([^"]*)"', args_str)
            if m:
                query = m.group(1)[:120]

            tool_display = _TOOL_DISPLAY.get(tool, tool.replace("_", " ").title())

            events.append({
                "id": len(events),
                "status": "done",
                "text": tool_display,
                "query": query,
                "duration": f"{duration_ms / 1000:.1f}s" if duration_ms else "",
            })

    return {"events": events, "total": len(events)}


# ── Session-scoped Stats ────────────────────────────────────────────────────

# Ordered list of pipeline phases as they appear during execution.
# These match the phase="..." values in trace("agent", "phase_transition", ...)
# The research loop itself is tracked via event="research_start" in trace.jsonl.
_PIPELINE_PHASES = [
    "research_loop",
    "adversarial",
    "synthesis",
    "outline_generation",
    "section_mapping",
    "section_drafting",
    "iterative_refinement",
    "quality_audit",
    "citation_validation",
    "presentation",
]


def _read_session_stats(session_id: str) -> dict:
    """Read per-session stats from persisted files in output/{session_id}/.

    Parses:
      - tool_log.jsonl  → per-round subagent data, search counts
      - trace.jsonl     → phase transitions, timestamps
      - sources.json    → unique source count
      - audit.json      → quality score
    """
    session_dir = OUTPUT_DIR / session_id
    if not session_dir.exists():
        return {"session_id": session_id, "state": "no_data"}

    # ── tool_log.jsonl ─────────────────────────────────────────────────────
    rounds: dict[str | int, dict] = {}  # round_label → {searches, subagents, queries}
    total_searches = 0
    total_subagents = 0
    errors = 0
    first_ts = None
    last_ts = None

    tool_log_path = session_dir / "tool_log.jsonl"
    if tool_log_path.exists():
        for line in tool_log_path.read_text(encoding="utf-8").strip().splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            # Format 1: round-based logs with {round, tool_calls_made, success, query}
            # Format 2: DAG/per-tool logs with {agent_id, step, tool, args_summary, duration_ms}
            rnd = entry.get("round")
            if rnd is not None:
                # Round-based format
                tc = entry.get("tool_calls_made", 0)
                success = entry.get("success", True)
                total_searches += tc
                total_subagents += 1
                if not success:
                    errors += 1
                if rnd not in rounds:
                    rounds[rnd] = {"searches": 0, "subagents": 0, "queries": []}
                rounds[rnd]["searches"] += tc
                rounds[rnd]["subagents"] += 1
                rounds[rnd]["queries"].append(entry.get("query", ""))
            else:
                # Per-tool format (DAG / direct tool calls)
                total_searches += 1
                total_subagents += 1
                tool_name = entry.get("tool", "unknown")
                agent_id = entry.get("agent_id", "unknown")
                duration_ms = entry.get("duration_ms", 0)
                if entry.get("success") is False:
                    errors += 1

                # Group by agent_id as "round"
                group_key = agent_id
                if group_key not in rounds:
                    rounds[group_key] = {"searches": 0, "subagents": 0, "queries": []}
                rounds[group_key]["searches"] += 1
                rounds[group_key]["subagents"] += 1
                # Extract query from args_summary
                args = entry.get("args_summary", "")
                q_match = re.search(r"'query':\s*'([^']*)'", args) if args else None
                rounds[group_key]["queries"].append(q_match.group(1) if q_match else tool_name)

    # ── trace.jsonl ────────────────────────────────────────────────────────
    phases_completed: list[str] = []
    current_phase: str | None = None
    phase_ts: dict[str, float] = {}  # phase → timestamp
    research_start_ts: float | None = None
    research_end_ts: float | None = None

    trace_path = session_dir / "trace.jsonl"
    if trace_path.exists():
        for line in trace_path.read_text(encoding="utf-8").strip().splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts = entry.get("ts")
            if first_ts is None and ts:
                first_ts = ts
            if ts:
                last_ts = ts

            # research_start is a separate event, not a phase_transition
            if entry.get("event") == "research_start" and ts:
                research_start_ts = ts
                if "research_loop" not in phases_completed:
                    current_phase = "research_loop"
                continue

            if entry.get("event") == "phase_transition":
                phase = entry.get("phase", "")
                if ts:
                    phase_ts[phase] = ts
                if phase == "presentation":
                    # Mark the current phase as done, then presentation
                    if current_phase and current_phase not in phases_completed:
                        phases_completed.append(current_phase)
                    phases_completed.append(phase)
                    research_end_ts = ts
                    current_phase = None
                else:
                    # Mark previous phase as completed
                    if current_phase and current_phase not in phases_completed:
                        phases_completed.append(current_phase)
                    current_phase = phase

    # Build pipeline status
    pipeline = []
    for phase_name in _PIPELINE_PHASES:
        if phase_name in phases_completed:
            pipeline.append({"phase": phase_name, "status": "done"})
        elif phase_name == current_phase:
            pipeline.append({"phase": phase_name, "status": "active"})
        else:
            pipeline.append({"phase": phase_name, "status": "pending"})

    # If research_start was logged but no phase transitions were recorded,
    # the agent doesn't emit phase_transition events. Infer from file presence
    # and mark everything as done if the session reached presentation.
    if research_start_ts and not phases_completed:
        for p in pipeline:
            p["status"] = "done"

    # Compute elapsed
    elapsed_s = None
    if research_start_ts and research_end_ts:
        elapsed_s = round(research_end_ts - research_start_ts, 1)
    elif research_start_ts and last_ts:
        elapsed_s = round(last_ts - research_start_ts, 1)

    # ── sources.json ───────────────────────────────────────────────────────
    sources_count = 0
    sources_path = session_dir / "sources.json"
    if sources_path.exists():
        try:
            sources_data = json.loads(sources_path.read_text(encoding="utf-8"))
            sources_count = len(sources_data) if isinstance(sources_data, list) else 0
        except (json.JSONDecodeError, ValueError):
            pass
    elif total_searches > 0:
        # No sources.json written (round-based path doesn't create it).
        # Estimate from unique queries in tool_log as a rough proxy.
        sources_count = total_searches

    # ── audit.json ─────────────────────────────────────────────────────────
    audit_score = None
    audit_path = session_dir / "audit.json"
    if audit_path.exists():
        try:
            audit_data = json.loads(audit_path.read_text(encoding="utf-8"))
            audit_score = audit_data.get("score")
        except (json.JSONDecodeError, ValueError):
            pass

    # ── Build rounds list (sorted) ────────────────────────────────────────
    def _round_sort_key(r):
        if isinstance(r, int):
            return (0, r)
        if isinstance(r, str) and r.isdigit():
            return (0, int(r))
        if r == "catchup":
            return (1, 0)
        return (2, 0)

    rounds_list = []
    for rnd in sorted(rounds.keys(), key=_round_sort_key):
        # Skip entries with no searches and no queries (noise from sub-agent logs)
        info = rounds[rnd]
        if info["searches"] == 0 and not any(info["queries"]):
            continue
        rounds_list.append({
            "round": rnd,
            "searches": info["searches"],
            "subagents": info["subagents"],
            "queries": info["queries"],
        })

    return {
        "session_id": session_id,
        "total_searches": total_searches,
        "total_subagents": total_subagents,
        "sources_collected": sources_count,
        "errors": errors,
        "elapsed_s": elapsed_s,
        "audit_score": audit_score,
        "rounds": rounds_list,
        "pipeline": pipeline,
        "phase_timestamps": {k: v for k, v in phase_ts.items()},
    }


@app.get("/api/sessions/{session_id}/stats")
async def session_stats_endpoint(session_id: str):
    """Per-session stats derived from persisted output files.

    Reads tool_log.jsonl, trace.jsonl, sources.json, audit.json.
    Works even if the user refreshes mid-execution or returns later.
    """
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    stats = _read_session_stats(session_id)
    stats["state"] = session["state"]
    return stats


# ── Global Stats ──────────────────────────────────────────────────────────────

@app.get("/api/stats")
async def stats_endpoint():
    """Return model pool, report pool, groq_call, and tool executor stats."""
    from research_agent.dag.groq_client import get_token_stats

    stats = {
        "research_pool": agent.model_pool.get_stats(),
        "report_pool": agent.report_pool.get_stats(),
        "groq_direct": get_token_stats(),
        "tools": {
            "total_calls": agent.tool_executor.total_calls,
            "total_duration_ms": agent.tool_executor.total_duration_ms,
            "calls_by_tool": agent.tool_executor.calls_by_tool,
        },
    }
    return stats


@app.post("/api/stats/reset")
async def stats_reset_endpoint():
    """Reset all stats counters to zero."""
    from research_agent.dag.groq_client import reset_token_stats

    for s in agent.model_pool._stats.values():
        s.request_count = 0
        s.error_count = 0
        s.prompt_tokens = 0
        s.completion_tokens = 0
    for s in agent.report_pool._stats.values():
        s.request_count = 0
        s.error_count = 0
        s.prompt_tokens = 0
        s.completion_tokens = 0
    reset_token_stats()
    agent.tool_executor.total_calls = 0
    agent.tool_executor.total_duration_ms = 0
    agent.tool_executor.calls_by_tool = {}
    return {"status": "reset"}


# ── Run ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run("research_agent.api.server:app", host="0.0.0.0", port=8000, reload=True)
