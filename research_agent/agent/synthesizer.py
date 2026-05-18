"""SynthesizerAgent for grouping and deduplicating research findings.

Uses groq_call with gpt-oss-120b for strongest thematic reasoning.
No longer depends on model_pool — pinned to the best available model.
"""

import json
import logging
import time
from typing import Any

from research_agent.dag.groq_client import groq_call
from research_agent.dag.registry import AgentRole
from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)

# Strict JSON schema for audit output
AUDIT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "AuditResult",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "score": {"type": "integer"},
                "hallucinations": {"type": "array", "items": {"type": "string"}},
                "omissions": {"type": "array", "items": {"type": "string"}},
                "suggestions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["score", "hallucinations", "omissions", "suggestions"],
            "additionalProperties": False,
        },
    },
}


class SynthesizerAgent:
    """Agent that synthesizes multiple research findings into a thematic summary.

    Uses groq_call directly — no model_pool dependency.
    """

    async def synthesize(self, plan: str, findings: list[tuple[str, str]]) -> str:
        """Synthesize findings into a thematic summary.

        Args:
            plan: The original research plan.
            findings: List of (query, findings_text) tuples.
        """
        combined_findings = "\n\n".join([
            f"### Query: {q}\n{f}" for q, f in findings
        ])

        system_prompt = """You are a senior research synthesizer. Your task is to take multiple research findings
and organize them into a cohesive, thematic Master Fact Sheet.

## Instructions
1. **Group by Theme**: Instead of listing findings by query, group them into 5–8 logical research themes.
2. **Deduplicate**: If multiple subagents found the same fact, consolidate it into a single high-confidence claim.
3. **Flag Contradictions**: If sources disagree, explicitly highlight the conflict and the sources involved.
4. **Prioritize Metrics**: Ensure all specific numbers, percentages, and dollar amounts are preserved and grouped with their relevant theme.
5. **Score Confidence**: For each theme, provide an overall confidence level (High/Medium/Low) based on the quality and consistency of the sources.
6. **PRESERVE ALL SOURCE URLs**: Every URL from the input findings MUST appear in the output. Create a "Sources" subsection under each theme listing all relevant URLs. Do not summarize away or drop any source link.

## Output Format
Return a structured markdown document with themes as # or ## headings.
Include a "Key Metrics" section at the top of each theme.
Include a "Sources" section under each theme with the full URLs from the findings.
Include a "Contradictions & Gaps" section at the end of the document.
"""

        user_msg = f"""## Research Plan
{plan}

## Raw Findings
{combined_findings}
"""

        try:
            start = time.monotonic()
            trace("synthesizer", "synthesize_start", findings_count=len(findings),
                  prompt_chars=len(user_msg))
            result = await groq_call(
                role=AgentRole.SYNTHESIZER,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                max_tokens=16384,
            )
            duration_ms = int((time.monotonic() - start) * 1000)
            trace("synthesizer", "synthesize_complete", duration_ms=duration_ms,
                  output_chars=len(result), status="ok")
            return result
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            logger.error("Synthesis failed: %s", e)
            trace("synthesizer", "synthesize_error", duration_ms=duration_ms,
                  error=str(e)[:200])
            return "Synthesis failed due to an error."

    async def audit_report(self, report: str, master_findings: str) -> dict[str, Any]:
        """Audit the final report against the synthesized findings.

        Uses strict JSON output for guaranteed-valid audit results.
        """
        system_prompt = """You are a research auditor. Your task is to compare a research report against the Master Fact Sheet
and identify any factual errors, hallucinations, or major omissions.

## Tasks
1. **Fact-Check**: Identify any claims in the report that are NOT supported by the findings.
2. **Omission Check**: Identify any critical metrics or themes in the findings that were left out of the report.
3. **Tone Check**: Ensure the report maintains a formal, analytical register.

## Output Format (JSON ONLY)
{
  "score": 0-100,
  "hallucinations": ["list of unsupported claims"],
  "omissions": ["list of missing critical facts"],
  "suggestions": ["how to improve the report"]
}
"""

        user_msg = f"""## Master Fact Sheet
{master_findings}

## Final Report
{report}
"""

        try:
            start = time.monotonic()
            trace("synthesizer", "audit_start", report_chars=len(report),
                  findings_chars=len(master_findings))

            raw = await groq_call(
                role=AgentRole.AUDITOR,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                response_format=AUDIT_SCHEMA,
                max_tokens=4096,
            )
            result = json.loads(raw)
            duration_ms = int((time.monotonic() - start) * 1000)
            score = result.get("score", "N/A")
            trace("synthesizer", "audit_complete", duration_ms=duration_ms,
                  score=score, status="ok")
            return result
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            logger.error("Audit failed: %s", e)
            trace("synthesizer", "audit_error", duration_ms=duration_ms,
                  error=str(e)[:200])
            # Fallback: try without strict schema
            try:
                raw = await groq_call(
                    role=AgentRole.AUDITOR,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_msg},
                    ],
                    response_format={"type": "json_object"},
                    max_tokens=4096,
                )
                result = json.loads(raw)
                return result
            except Exception as e2:
                logger.error("Audit fallback also failed: %s", e2)
                return {"error": str(e)}
