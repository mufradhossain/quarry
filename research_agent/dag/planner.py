"""DAG Planner — generates structured research plans using strict output.

Uses gpt-oss-120b with strict structured output (constrained decoding)
so parse errors are impossible. Only API/network errors need retry.
"""

from __future__ import annotations

import asyncio
import json
import logging

from research_agent.dag.groq_client import groq_call
from research_agent.dag.models import DAGNode, ResearchDAG, strict_json_schema
from research_agent.dag.registry import AgentRole

logger = logging.getLogger(__name__)

# ── Structured output schema (strict mode on gpt-oss-120b) ────────────────────

PLANNER_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "ResearchDAG",
        "strict": True,
        "schema": strict_json_schema(ResearchDAG),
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
                max_tokens=32768,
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
        # Forgiving parser: strip extra fields, coerce types
        valid_nodes = []
        for n in nodes_data:
            if not isinstance(n, dict) or n.get("id") in existing_ids:
                continue
            # Only keep fields DAGNode accepts
            cleaned = {
                "id": str(n.get("id", f"ext_{len(valid_nodes)}")),
                "question": str(n.get("question", n.get("type", ""))),
                "depends_on": list(n.get("depends_on", [])),
                "apis_to_use": list(n.get("apis_to_use", [])),
            }
            # Coerce priority to int
            try:
                cleaned["priority"] = int(n.get("priority", 2))
            except (ValueError, TypeError):
                cleaned["priority"] = 2
            cleaned["estimated_complexity"] = str(n.get("estimated_complexity", "medium"))
            # Normalize complexity to valid values
            if cleaned["estimated_complexity"] not in ("low", "medium", "high"):
                cleaned["estimated_complexity"] = "medium"
            valid_nodes.append(DAGNode(**cleaned))
        return valid_nodes
    except Exception as e:
        logger.error("DAG extension parse failed: %s", e)
        return []
