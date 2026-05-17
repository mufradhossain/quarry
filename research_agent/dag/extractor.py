"""Extractor — post-ReAct structuring call.

After a Researcher subagent finishes its ReAct loop, this call converts
the free-text findings into a structured QuestionAnalysis using strict
structured output on gpt-oss-20b.
"""

from __future__ import annotations

import json

from research_agent.dag.groq_client import groq_call
from research_agent.dag.models import QuestionAnalysis
from research_agent.dag.registry import AgentRole

EXTRACT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "QuestionAnalysis",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "key_claims": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number"},
                "gaps": {"type": "array", "items": {"type": "string"}},
                "sources": {"type": "array", "items": {"type": "string"}},
                "had_missing_upstream": {"type": "boolean"},
            },
            "required": [
                "summary",
                "key_claims",
                "confidence",
                "gaps",
                "sources",
                "had_missing_upstream",
            ],
            "additionalProperties": False,
        },
    },
}


async def extract_analysis(
    node_id: str,
    question: str,
    raw_findings: str,
    had_missing_upstream: bool,
) -> QuestionAnalysis:
    """Extract structured analysis from free-text researcher findings."""
    messages = [
        {
            "role": "user",
            "content": (
                "Extract structured analysis from these research findings.\n\n"
                f"Sub-question: {question}\n"
                f"Had missing upstream data: {had_missing_upstream}\n\n"
                f"Raw findings:\n{raw_findings}\n\n"
                "Be honest about confidence — low if upstream data was missing or sources were sparse."
            ),
        }
    ]

    raw = await groq_call(
        role=AgentRole.EXTRACTOR,
        messages=messages,
        response_format=EXTRACT_SCHEMA,
    )
    data = json.loads(raw)
    return QuestionAnalysis(node_id=node_id, **data)
