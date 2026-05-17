"""Pydantic request/response models for the FastAPI server."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


# ── Requests ──────────────────────────────────────────────────────────────────

class CreateSessionRequest(BaseModel):
    title: str = Field(default="", description="Optional title for the session")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="User message")
    model: Optional[str] = None


class ExecuteRequest(BaseModel):
    plan: Optional[str] = Field(default=None, description="Override research plan (uses session plan if omitted)")
    model: Optional[str] = None
    max_steps: int = Field(default=25, ge=1, le=100)
    depth: str = Field(
        default="deep",
        description="Research depth mode: 'quick' (20 searches), 'regular' (100 searches), 'deep' (250 searches)",
    )


class PatchSessionRequest(BaseModel):
    title: Optional[str] = None
    state: Optional[str] = None
    plan: Optional[str] = None


# ── Responses ─────────────────────────────────────────────────────────────────

class SessionResponse(BaseModel):
    id: str
    title: str
    state: str
    plan: str
    created_at: str
    updated_at: str


class SessionListResponse(BaseModel):
    sessions: list[SessionResponse]


class MessageResponse(BaseModel):
    id: int
    session_id: str
    role: str
    content: str
    tool_call_id: Optional[str] = None
    metadata: Optional[str] = None
    created_at: str


class MessageListResponse(BaseModel):
    messages: list[MessageResponse]


class ChatResponse(BaseModel):
    reply: str
    state: str


class TraceResponse(BaseModel):
    id: int
    session_id: str
    step: int
    tool_name: str
    tool_args: str
    tool_result: str
    duration_ms: Optional[int] = None
    created_at: str


class TraceListResponse(BaseModel):
    traces: list[TraceResponse]


class OutputResponse(BaseModel):
    id: int
    session_id: str
    filename: str
    file_size: int
    file_type: str
    created_at: str


class OutputListResponse(BaseModel):
    outputs: list[OutputResponse]


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None
