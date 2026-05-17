"""DAG Planner — generates structured research plans using strict output.

Uses gpt-oss-120b with strict structured output (constrained decoding)
so parse errors are impossible. Only API/network errors need retry.
"""

from __future__ import annotations

import asyncio
import json
import logging

from research_agent.dag.groq_client import groq_call
from research_agent.dag.models import DAGNode, ResearchDAG
from research_agent.dag.registry import AgentRole

logger = logging.getLogger(__name__)

# ── Structured output schema (strict mode on gpt-oss-120b) ────────────────────

PLANNER_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "ResearchDAG",
        "strict": True,
        "schema": ResearchDAG.model_json_schema(),
    },
}

PLANNER_SYSTEM = """\
You are a research planning expert. Decompose the topic into a DAG of sub-questions.

Rules:
- Each node answers exactly ONE focused sub-question
- depends_on lists node IDs whose answers inform this node
- Root nodes (no dependencies) will be researched first in parallel
- 4-8 nodes ideal, max 12
- No circular dependencies"""


async def build_dag(topic: str, clarifications: str = "") -> ResearchDAG:
    """Generate a research DAG from the topic. Retries 3x on API errors."""
    user_content = f"Topic: {topic}"
    if clarifications:
        user_content += f"\n\nUser clarifications: {clarifications}"

    messages = [
        {"role": "system", "content": PLANNER_SYSTEM},
        {"role": "user", "content": user_content},
    ]

    # Bug 5 fix: retry loop for API/network errors
    for attempt in range(3):
        try:
            raw = await groq_call(
                role=AgentRole.PLANNER,
                messages=messages,
                response_format=PLANNER_RESPONSE_FORMAT,
            )
            return ResearchDAG.model_validate_json(raw)
        except Exception as e:
            if attempt == 2:
                logger.error("Planner failed after 3 attempts — aborting session.")
                raise
            logger.warning(
                "Planner API error (attempt %d/3): %s. Retrying in 2s.",
                attempt + 1,
                e,
            )
            await asyncio.sleep(2)

    # unreachable, but satisfies type checker
    raise RuntimeError("Planner retry loop exited unexpectedly")


async def extend_dag(dag: ResearchDAG, gaps: list[str]) -> list[DAGNode]:
    """Outer loop: add new nodes for critical gaps found during execution."""
    existing_ids = {n.id for n in dag.nodes}

    messages = [
        {
            "role": "user",
            "content": (
                "Research gaps found after executing this DAG:\n"
                + "\n".join(f"- {g}" for g in gaps)
                + f"\n\nExisting node IDs: {[n.id for n in dag.nodes]}"
                "\n\nCreate 1-3 NEW nodes to address these gaps. "
                'Respond with a JSON object: {"nodes": [...]}. '
                "New IDs must not conflict with existing ones."
            ),
        }
    ]

    raw = await groq_call(
        role=AgentRole.PLANNER,
        messages=messages,
        response_format={"type": "json_object"},
        extra_params={"reasoning_effort": "low"},
    )

    try:
        data = json.loads(raw)
        nodes_data = data if isinstance(data, list) else data.get("nodes", [])
        return [
            DAGNode(**n) for n in nodes_data if n.get("id") not in existing_ids
        ]
    except Exception as e:
        logger.error("DAG extension parse failed: %s", e)
        return []
