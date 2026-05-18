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
    SYNTHESIZER = "synthesizer"
    AUDITOR = "auditor"
    SECTION_MAPPER = "section_mapper"


# ── Model Assignments ─────────────────────────────────────────────────────────

GROQ_MODELS: dict[AgentRole, str] = {
    AgentRole.CLARIFIER: "llama-3.1-8b-instant",
    AgentRole.PLANNER: "openai/gpt-oss-120b",
    AgentRole.ORCHESTRATOR: "openai/gpt-oss-120b",
    AgentRole.RESEARCHER: "llama-3.3-70b-versatile",   # 70B reasoning for better search queries
    AgentRole.EXTRACTOR: "openai/gpt-oss-120b",         # strict mode, no tools needed
    AgentRole.CRITIC: "llama-3.3-70b-versatile",        # 70B for better quality judgment
    AgentRole.WRITER: "openai/gpt-oss-120b",            # 65K completion, strongest for prose
    AgentRole.SYNTHESIZER: "openai/gpt-oss-120b",       # strongest reasoning for theme grouping
    AgentRole.AUDITOR: "openai/gpt-oss-120b",           # strict JSON audit
    AgentRole.SECTION_MAPPER: "openai/gpt-oss-120b",    # strict JSON section mapping
}

# reasoning_effort per role (None = don't send the param)
REASONING_EFFORT: dict[AgentRole, str | None] = {
    AgentRole.PLANNER: "high",
    AgentRole.ORCHESTRATOR: "low",
    AgentRole.RESEARCHER: None,       # llama-3.3-70b doesn't support reasoning_effort
    AgentRole.EXTRACTOR: None,
    AgentRole.CRITIC: None,
    AgentRole.WRITER: "high",
    AgentRole.SYNTHESIZER: None,
    AgentRole.AUDITOR: None,
    AgentRole.SECTION_MAPPER: None,
}

# ── Per-Complexity Step Limits (decision #5) ──────────────────────────────────

STEPS_BY_COMPLEXITY: dict[str, int] = {
    "low": 6,
    "medium": 12,
    "high": 20,
}

# ── Concurrency Semaphores (decision #3: developer plan limits) ───────────────

SEMAPHORES: dict[AgentRole, asyncio.Semaphore] = {
    AgentRole.RESEARCHER: asyncio.Semaphore(6),      # llama-70b, 300K TPM
    AgentRole.CRITIC: asyncio.Semaphore(6),          # llama-70b, shares pool with researcher
    AgentRole.EXTRACTOR: asyncio.Semaphore(8),       # gpt-oss-120b, separate pool
    AgentRole.PLANNER: asyncio.Semaphore(1),         # serial
    AgentRole.WRITER: asyncio.Semaphore(1),          # serial
    AgentRole.SYNTHESIZER: asyncio.Semaphore(2),     # gpt-oss-120b
    AgentRole.AUDITOR: asyncio.Semaphore(2),         # gpt-oss-120b
    AgentRole.SECTION_MAPPER: asyncio.Semaphore(2),  # gpt-oss-120b
}

# ── Limits ────────────────────────────────────────────────────────────────────

MAX_NODE_RETRIES = 2     # per-node (decision #7)
MAX_DAG_REVISIONS = 1    # outer double-loop cap (bug 7)

# ── Feature Flag (decision #4: default off) ───────────────────────────────────

USE_DAG = False
