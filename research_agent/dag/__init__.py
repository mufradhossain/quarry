"""DAG-based research orchestration system.

This package implements the collaborative deep research architecture
with model-stratified agents and topological DAG execution.

Activated via the USE_DAG feature flag in registry.py or env var.
"""

from research_agent.dag.orchestrator import DAGOrchestrator
from research_agent.dag.planner import build_dag, extend_dag
from research_agent.dag.models import (
    DAGNode,
    ResearchDAG,
    NodeResult,
    NodeStatus,
    QuestionAnalysis,
    CriticReport,
)
from research_agent.dag.registry import USE_DAG

__all__ = [
    "DAGOrchestrator",
    "build_dag",
    "extend_dag",
    "DAGNode",
    "ResearchDAG",
    "NodeResult",
    "NodeStatus",
    "QuestionAnalysis",
    "CriticReport",
    "USE_DAG",
]
