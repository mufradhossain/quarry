"""Model registry, semaphore pool, and feature flags for DAG agents."""

from __future__ import annotations

import asyncio
from enum import Enum


class AgentRole(str, Enum):
    CLARIFIER = "clarifier"
    PLANNER = "planner"
    ORCHESTRATOR = "orchestrator"
    RESEARCHER = "researcher"
    CRITIC = "critic"
    WRITER = "writer"
    EXTRACTOR = "extractor"  # post-ReAct structuring call (decision #2)


# ── Model Assignments ─────────────────────────────────────────────────────────

GROQ_MODELS: dict[AgentRole, str] = {
    AgentRole.CLARIFIER: "llama-3.1-8b-instant",
    AgentRole.PLANNER: "openai/gpt-oss-120b",
    AgentRole.ORCHESTRATOR: "openai/gpt-oss-120b",
    AgentRole.RESEARCHER: "openai/gpt-oss-20b",
    AgentRole.EXTRACTOR: "openai/gpt-oss-20b",
    AgentRole.CRITIC: "qwen/qwen3-32b",
    AgentRole.WRITER: "llama-3.1-8b-instant",
}

# reasoning_effort per role (None = don't send the param)
REASONING_EFFORT: dict[AgentRole, str | None] = {
    AgentRole.PLANNER: "high",
    AgentRole.ORCHESTRATOR: "low",
    AgentRole.RESEARCHER: "low",
    AgentRole.EXTRACTOR: None,
    AgentRole.CRITIC: "default",  # qwen3 param name
}

# ── Per-Complexity Step Limits (decision #5) ──────────────────────────────────

STEPS_BY_COMPLEXITY: dict[str, int] = {
    "low": 6,
    "medium": 12,
    "high": 20,
}

# ── Concurrency Semaphores (decision #3: developer plan limits) ───────────────

SEMAPHORES: dict[AgentRole, asyncio.Semaphore] = {
    AgentRole.RESEARCHER: asyncio.Semaphore(8),  # gpt-oss-20b, 250K TPM
    AgentRole.CRITIC: asyncio.Semaphore(5),      # qwen3-32b, 300K TPM
    AgentRole.EXTRACTOR: asyncio.Semaphore(8),   # gpt-oss-20b, same pool
    AgentRole.PLANNER: asyncio.Semaphore(1),     # serial
    AgentRole.WRITER: asyncio.Semaphore(1),      # serial
}

# ── Limits ────────────────────────────────────────────────────────────────────

MAX_NODE_RETRIES = 2     # per-node (decision #7)
MAX_DAG_REVISIONS = 1    # outer double-loop cap (bug 7)

# ── Feature Flag (decision #4: default off) ───────────────────────────────────

USE_DAG = False
