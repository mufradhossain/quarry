"""Critic — validates research findings using qwen3-32b.

Uses json_object mode (not strict json_schema) because qwen3-32b
does not support strict mode. Manual .get() validation with safe defaults.
"""

from __future__ import annotations

import json
import logging

from research_agent.dag.groq_client import groq_call
from research_agent.dag.models import CriticReport, QuestionAnalysis
from research_agent.dag.registry import AgentRole

logger = logging.getLogger(__name__)

CRITIC_RESPONSE_FORMAT = {"type": "json_object"}

CRITIC_SYSTEM = """\
You are a research quality validator for a SECONDARY RESEARCH system.
The system can only search the web and academic databases — it cannot conduct
field surveys, interviews, or primary data collection.

Always respond with valid JSON only. Output this exact structure — no extra keys:
{
  "passes": true or false,
  "confidence": 0.0 to 1.0,
  "issues": ["..."],
  "gaps": ["..."],
  "retry_needed": true or false,
  "retry_guidance": "..."
}

IMPORTANT EVALUATION RULES:
- This is desk/secondary research. Do NOT request primary data collection (surveys, interviews, field studies, experiments).
- Accept findings that cite secondary sources (reports, studies, news articles, academic papers).
- Only request retry if: claims are unsubstantiated, key facts are missing, or sources are clearly unreliable.
- A confidence of 0.4+ with secondary sources is acceptable — do not demand higher certainty.
- retry_guidance should suggest specific SEARCH QUERIES or TOPICS to investigate, not field methods."""


async def validate(
    question: str,
    analysis: QuestionAnalysis,
    prior_summaries: dict[str, str],
) -> CriticReport:
    """Validate researcher findings against the sub-question and prior context."""
    prior_text = (
        "\n".join(f"  [{nid}]: {s}" for nid, s in prior_summaries.items())
        or "None"
    )

    messages = [
        {"role": "system", "content": CRITIC_SYSTEM},
        {
            "role": "user",
            "content": (
                "Validate these research findings.\n\n"
                f"Sub-question: {question}\n"
                f"Confidence reported: {analysis.confidence}\n"
                f"Key claims: {analysis.key_claims}\n"
                f"Gaps identified: {analysis.gaps}\n"
                f"Had missing upstream data: {analysis.had_missing_upstream}\n\n"
                f"Prior node context:\n{prior_text}\n\n"
                "Set retry_needed=true only if findings are materially insufficient."
            ),
        },
    ]

    raw = await groq_call(
        role=AgentRole.CRITIC,
        messages=messages,
        response_format=CRITIC_RESPONSE_FORMAT,
    )

    # Manual validation — qwen3 doesn't support strict mode
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("Critic JSON parse failed: %s. Defaulting to pass.", e)
        data = {}

    return CriticReport(
        passes=data.get("passes", True),
        confidence=data.get("confidence", 0.5),
        issues=data.get("issues", []),
        gaps=data.get("gaps", []),
        retry_needed=data.get("retry_needed", False),
        retry_guidance=data.get("retry_guidance", ""),
    )
