"""Extractor — post-ReAct structuring call.

After a Researcher subagent finishes its ReAct loop, this call converts
the free-text findings into a structured QuestionAnalysis using strict
structured output on gpt-oss-20b. Falls back to json_object mode if
strict mode fails (gpt-oss-20b sometimes omits required fields).
"""

from __future__ import annotations

import json
import logging

from research_agent.dag.groq_client import groq_call
from research_agent.dag.models import QuestionAnalysis
from research_agent.dag.registry import AgentRole

logger = logging.getLogger(__name__)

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

FALLBACK_PROMPT = (
    "Extract structured analysis from these research findings.\n\n"
    "Respond with a JSON object with these keys:\n"
    '- "summary": string summarizing findings\n'
    '- "key_claims": array of strings, main claims found\n'
    '- "confidence": number 0-1, how confident in findings\n'
    '- "gaps": array of strings, what information is still missing\n'
    '- "sources": array of strings, URLs or source references\n'
    '- "had_missing_upstream": boolean, whether upstream dependency data was missing\n\n'
    "{context}\n\n"
    "Be honest about confidence — low if upstream data was missing or sources were sparse."
)


def _safe_parse(data: dict, node_id: str, had_missing_upstream: bool) -> QuestionAnalysis:
    """Forgiving parser for json_object fallback — fills defaults for missing fields."""
    return QuestionAnalysis(
        node_id=node_id,
        summary=str(data.get("summary", "No summary extracted")),
        key_claims=list(data.get("key_claims", [])),
        confidence=float(data.get("confidence", 0.3)),
        gaps=list(data.get("gaps", [])),
        sources=list(data.get("sources", [])),
        had_missing_upstream=bool(data.get("had_missing_upstream", had_missing_upstream)),
    )


async def extract_analysis(
    node_id: str,
    question: str,
    raw_findings: str,
    had_missing_upstream: bool,
) -> QuestionAnalysis:
    """Extract structured analysis from free-text researcher findings.

    Tries strict mode first; falls back to json_object mode with
    forgiving parsing if the model fails to produce valid strict JSON.
    """
    context = (
        f"Sub-question: {question}\n"
        f"Had missing upstream data: {had_missing_upstream}\n\n"
        f"Raw findings:\n{raw_findings}"
    )

    messages_strict = [
        {
            "role": "user",
            "content": (
                "Extract structured analysis from these research findings.\n\n"
                f"{context}\n\n"
                "Be honest about confidence — low if upstream data was missing or sources were sparse."
            ),
        }
    ]

    # Try strict mode first
    try:
        raw = await groq_call(
            role=AgentRole.EXTRACTOR,
            messages=messages_strict,
            response_format=EXTRACT_SCHEMA,
        )
        data = json.loads(raw)
        return QuestionAnalysis(node_id=node_id, **data)
    except Exception as e:
        err_str = str(e)
        if "json_validate_failed" not in err_str and "invalid_request_error" not in err_str:
            raise
        logger.warning("Extractor strict mode failed for node %s: %s. Falling back to json_object.", node_id, e)

    # Fallback: json_object mode with forgiving parser
    messages_fallback = [
        {
            "role": "user",
            "content": FALLBACK_PROMPT.format(context=context),
        }
    ]
    raw = await groq_call(
        role=AgentRole.EXTRACTOR,
        messages=messages_fallback,
        response_format={"type": "json_object"},
    )
    data = json.loads(raw)
    return _safe_parse(data, node_id, had_missing_upstream)
