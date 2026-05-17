"""Centralized tracing for the research agent.

Every significant event is logged to:
  1. Session trace file: output/{session_id}/trace.jsonl
  2. Python logging (DEBUG level)

Uses contextvars so session_id propagates automatically across
async tasks and threads — no need to pass it through every function.
"""

import contextvars
import json
import logging
import time
import threading
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger("research_agent.trace")

# ── Session context ──────────────────────────────────────────────────────────

_current_session: contextvars.ContextVar[str] = contextvars.ContextVar(
    "trace_session_id", default=""
)


def set_session(session_id: str) -> None:
    """Set the current session for trace logging."""
    _current_session.set(session_id)


def get_session() -> str:
    """Get the current session ID from context."""
    return _current_session.get()


# ── File writer ──────────────────────────────────────────────────────────────

_output_dir = Path(__file__).parent.parent.parent / "output"
_file_lock = threading.Lock()


def _write_trace(session_id: str, entry: dict) -> None:
    """Append a trace entry to the session's trace.jsonl file."""
    if not session_id:
        return
    try:
        trace_dir = _output_dir / session_id
        trace_dir.mkdir(parents=True, exist_ok=True)
        trace_path = trace_dir / "trace.jsonl"
        with _file_lock:
            with open(trace_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.warning("Failed to write trace: %s", e)


# ── Public API ───────────────────────────────────────────────────────────────

def trace(
    component: str,
    event: str,
    session_id: str = "",
    **details,
) -> None:
    """Log a trace event.

    Args:
        component: Source module (e.g. "model_pool", "serper", "tool_executor").
        event: Event type (e.g. "llm_call", "api_call", "phase_transition").
        session_id: Override session ID (uses context if empty).
        **details: Arbitrary key-value pairs to include in the trace entry.
    """
    sid = session_id or get_session()
    entry = {
        "ts": time.time(),
        "component": component,
        "event": event,
        **details,
    }
    _write_trace(sid, entry)
    logger.debug("[%s] %s %s", component, event, details)


@contextmanager
def span(component: str, event: str, session_id: str = "", **details):
    """Context manager that traces execution duration.

    Adds `duration_ms` to the trace entry automatically.
    If an exception occurs, adds `error` to the entry.

    Usage:
        with tracer.span("serper", "api_call", query="climate"):
            result = call_api()
    """
    sid = session_id or get_session()
    start = time.monotonic()
    error = None
    try:
        yield
    except Exception as e:
        error = str(e)[:500]
        raise
    finally:
        duration_ms = int((time.monotonic() - start) * 1000)
        entry = {
            "ts": time.time(),
            "component": component,
            "event": event,
            "duration_ms": duration_ms,
            **details,
        }
        if error:
            entry["error"] = error
            entry["status"] = "error"
        else:
            entry["status"] = "ok"
        _write_trace(sid, entry)
        logger.debug(
            "[%s] %s %dms %s", component, event, duration_ms,
            f"ERROR: {error[:100]}" if error else "ok",
        )
