"""SSE event types for streaming research execution progress."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SSEEvent:
    """Server-Sent Event payload."""
    event: str
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"event": self.event, "data": self.data}


# ── Event type constants ──────────────────────────────────────────────────────

EVENT_THINKING = "thinking"           # Agent is reasoning
EVENT_TOOL_CALL = "tool_call"         # Agent is calling a tool
EVENT_TOOL_RESULT = "tool_result"     # Tool execution result
EVENT_FILE_CREATED = "file_created"   # New file saved to output/
EVENT_PROGRESS = "progress"           # Step progress (e.g. "step 3/25")
EVENT_STATE_CHANGE = "state_change"   # Session state transition
EVENT_TEXT = "text"                    # Partial text output
EVENT_ERROR = "error"                  # Error occurred
EVENT_DONE = "done"                    # Execution complete


def thinking_event(content: str) -> SSEEvent:
    return SSEEvent(event=EVENT_THINKING, data={"content": content})


def tool_call_event(step: int, tool_name: str, tool_args: dict) -> SSEEvent:
    return SSEEvent(event=EVENT_TOOL_CALL, data={"step": step, "tool": tool_name, "args": tool_args})


def tool_result_event(step: int, tool_name: str, result: str, duration_ms: int = None) -> SSEEvent:
    data = {"step": step, "tool": tool_name, "result": result[:2000]}
    if duration_ms is not None:
        data["duration_ms"] = duration_ms
    return SSEEvent(event=EVENT_TOOL_RESULT, data=data)


def file_created_event(filename: str, file_size: int) -> SSEEvent:
    return SSEEvent(event=EVENT_FILE_CREATED, data={"filename": filename, "size": file_size})


def progress_event(step: int, max_steps: int) -> SSEEvent:
    return SSEEvent(event=EVENT_PROGRESS, data={"step": step, "max_steps": max_steps})


def state_change_event(old_state: str, new_state: str) -> SSEEvent:
    return SSEEvent(event=EVENT_STATE_CHANGE, data={"from": old_state, "to": new_state})


def text_event(content: str) -> SSEEvent:
    return SSEEvent(event=EVENT_TEXT, data={"content": content})


def error_event(message: str) -> SSEEvent:
    return SSEEvent(event=EVENT_ERROR, data={"message": message})


def done_event(summary: str = "") -> SSEEvent:
    return SSEEvent(event=EVENT_DONE, data={"summary": summary})
