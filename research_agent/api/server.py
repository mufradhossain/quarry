"""FastAPI server for Research Agent v2."""

import json
import logging
import os
import time
import uuid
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

app = FastAPI(title="Research Agent v2", version="2.0.0")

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

@app.get("/api/sessions/{session_id}/outputs", response_model=OutputListResponse)
async def get_outputs_endpoint(session_id: str):
    session = await db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    outputs = await db.get_outputs(session_id)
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


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/api/stats")
async def stats_endpoint():
    """Return model pool, tool executor, and rate limiter stats for monitoring."""
    stats = agent.model_pool.get_stats()
    stats["tools"] = {
        "total_calls": agent.tool_executor.total_calls,
        "total_duration_ms": agent.tool_executor.total_duration_ms,
        "calls_by_tool": agent.tool_executor.calls_by_tool,
    }
    return stats


@app.post("/api/stats/reset")
async def stats_reset_endpoint():
    """Reset all stats counters to zero."""
    for s in agent.model_pool._stats.values():
        s.request_count = 0
        s.error_count = 0
        s.prompt_tokens = 0
        s.completion_tokens = 0
    agent.tool_executor.total_calls = 0
    agent.tool_executor.total_duration_ms = 0
    agent.tool_executor.calls_by_tool = {}
    return {"status": "reset"}


# ── Run ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run("research_agent.api.server:app", host="0.0.0.0", port=8000, reload=True)
