"""Shared Pydantic models for the DAG-based research system."""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel


# ── Enums ─────────────────────────────────────────────────────────────────────

class NodeStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


# ── DAG Structure ─────────────────────────────────────────────────────────────

class DAGNode(BaseModel):
    id: str
    question: str
    depends_on: List[str] = []
    apis_to_use: List[str] = []  # suggestion only (decision #6)
    priority: int = 1
    estimated_complexity: str = "medium"  # "low" | "medium" | "high"


class ResearchDAG(BaseModel):
    topic: str
    nodes: List[DAGNode]
    root_nodes: List[str]
    final_synthesis_note: str


# ── Agent Outputs ─────────────────────────────────────────────────────────────

class QuestionAnalysis(BaseModel):
    node_id: str
    summary: str
    key_claims: List[str]
    confidence: float  # 0.0-1.0
    gaps: List[str]
    sources: List[str]
    had_missing_upstream: bool = False  # decision #1 flag


class CriticReport(BaseModel):
    passes: bool
    confidence: float
    issues: List[str]
    gaps: List[str]
    retry_needed: bool
    retry_guidance: str = ""


# ── Orchestrator State ────────────────────────────────────────────────────────

class NodeResult(BaseModel):
    node: DAGNode
    raw_findings: str = ""
    analysis: Optional[QuestionAnalysis] = None
    critic_report: Optional[CriticReport] = None
    retry_count: int = 0  # per-node, max 2 (decision #7)
    status: NodeStatus = NodeStatus.PENDING
