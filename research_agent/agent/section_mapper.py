"""Section Mapper -- pre-writing step that maps raw findings to outline sections.

Uses gpt-oss-120b with json_object mode (not strict schema) because GPT OSS
tends to produce concatenated digit strings instead of integer arrays under
strict mode. Manual parsing handles both formats.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from research_agent.dag.groq_client import groq_call
from research_agent.dag.registry import AgentRole

logger = logging.getLogger(__name__)


@dataclass
class SectionMap:
    """Mapping of a single section to its relevant findings and sources."""
    section_index: int
    finding_indices: list[int] = field(default_factory=list)
    source_indices: list[int] = field(default_factory=list)


MAPPER_SYSTEM = """\
You are a research editor planning report sections. Your job is to map each \
report section to the research findings and sources that are most relevant to it.

Rules:
- Be generous: include marginally relevant findings rather than missing data
- Every finding should appear in at least one section
- A finding can appear in multiple sections if it's relevant to multiple topics
- Source indices reference the numbered source list
- Finding indices reference the numbered finding previews

## CRITICAL: Output Format
Respond with a JSON object with one key "sections" containing an array.
Each element must have: "section_index" (integer), "finding_indices" (array of integers), "source_indices" (array of integers).

Example:
{"sections": [{"section_index": 0, "finding_indices": [0, 2, 5], "source_indices": [1, 3, 7]}]}

IMPORTANT: finding_indices and source_indices MUST be arrays of separate integers, NOT concatenated digit strings.
WRONG: "finding_indices": ["0123"]   RIGHT: "finding_indices": [0, 1, 2, 3]
"""


def _to_int_list(val) -> list[int]:
    """Convert a value that might be a list of ints, a list of strings, or a
    concatenated digit string into a clean list of integers."""
    if isinstance(val, int):
        return [val]
    if isinstance(val, str):
        # "0123" -> [0, 1, 2, 3]
        return [int(ch) for ch in val if ch.isdigit()]
    if isinstance(val, list):
        result = []
        for item in val:
            if isinstance(item, int):
                result.append(item)
            elif isinstance(item, str):
                result.extend(int(ch) for ch in item if ch.isdigit())
        return result
    return []


async def map_sections(
    outline_sections: list[str],
    all_findings: list[tuple[str, str]],
    all_sources: list[dict],
) -> list[SectionMap]:
    """Map each outline section to its relevant findings and sources.

    Args:
        outline_sections: List of section titles from the outline.
        all_findings: List of (query, findings_text) tuples.
        all_sources: List of source dicts with url, title, etc.

    Returns:
        List of SectionMap, one per outline section. Falls back to
        full-context for every section if mapping fails.
    """
    if not outline_sections or not all_findings:
        return _fallback_map(outline_sections, all_findings, all_sources)

    # Build condensed finding previews (first 500 chars each) for the mapper
    finding_previews = []
    for i, (query, text) in enumerate(all_findings):
        preview = text[:500].replace("\n", " ").strip()
        finding_previews.append(f"[{i}] Query: {query[:100]}\n    Preview: {preview}")

    # Build numbered source list
    source_lines = []
    for i, s in enumerate(all_sources):
        title = s.get("title", "Source")[:80]
        url = s.get("url", "")[:120]
        source_lines.append(f"[{i}] {title} — {url}")

    # Deduplicate sources for the mapper (don't send duplicates)
    seen_urls: set[str] = set()
    unique_source_lines = []
    unique_source_map: list[int] = []  # maps unique index → original index
    for i, line in enumerate(source_lines):
        url = all_sources[i].get("url", "")
        if url and url not in seen_urls:
            seen_urls.add(url)
            unique_source_lines.append(line)
            unique_source_map.append(i)

    user_content = (
        "## Report Outline\n"
        + "\n".join(f"Section {i}: {s}" for i, s in enumerate(outline_sections))
        + "\n\n## Research Findings (condensed previews)\n"
        + "\n".join(finding_previews)
        + "\n\n## Available Sources\n"
        + "\n".join(unique_source_lines)
    )

    messages = [
        {"role": "system", "content": MAPPER_SYSTEM},
        {"role": "user", "content": user_content},
    ]

    try:
        raw = await groq_call(
            role=AgentRole.SECTION_MAPPER,
            messages=messages,
            response_format={"type": "json_object"},
            max_tokens=8192,
        )
        data = json.loads(raw)
        raw_maps = data.get("sections", [])

        result: list[SectionMap] = []
        for sm in raw_maps:
            raw_idx = sm.get("section_index", -1)
            idx = int(raw_idx) if not isinstance(raw_idx, int) else raw_idx
            if idx < 0 or idx >= len(outline_sections):
                continue

            # Parse finding indices (handles "0123" strings, int lists, etc.)
            finding_indices = [
                fi for fi in _to_int_list(sm.get("finding_indices", []))
                if 0 <= fi < len(all_findings)
            ]

            # Parse and map source indices back to original indices
            orig_source_indices = []
            for si in _to_int_list(sm.get("source_indices", [])):
                if 0 <= si < len(unique_source_map):
                    orig_source_indices.append(unique_source_map[si])

            result.append(SectionMap(
                section_index=idx,
                finding_indices=finding_indices,
                source_indices=orig_source_indices,
            ))

        # Ensure every section has a mapping (fill gaps with fallback)
        covered = {sm.section_index for sm in result}
        for i in range(len(outline_sections)):
            if i not in covered:
                result.append(SectionMap(section_index=i))

        return result

    except Exception as e:
        logger.warning("Section mapping failed, using fallback: %s", e)
        return _fallback_map(outline_sections, all_findings, all_sources)


def _fallback_map(
    outline_sections: list[str],
    all_findings: list[tuple[str, str]],
    all_sources: list[dict],
) -> list[SectionMap]:
    """Fallback: every section gets all findings and sources."""
    all_fi = list(range(len(all_findings)))
    all_si = list(range(len(all_sources)))
    return [
        SectionMap(section_index=i, finding_indices=all_fi, source_indices=all_si)
        for i in range(len(outline_sections))
    ]


def get_section_findings(
    section_map: SectionMap,
    all_findings: list[tuple[str, str]],
) -> str:
    """Build the raw findings text for a specific section."""
    parts = []
    for fi in section_map.finding_indices:
        if 0 <= fi < len(all_findings):
            query, text = all_findings[fi]
            parts.append(f"### Query: {query}\n{text}")
    return "\n\n".join(parts) if parts else ""


def get_section_sources(
    section_map: SectionMap,
    all_sources: list[dict],
) -> str:
    """Build a numbered source list for a specific section."""
    lines = []
    seen = set()
    for si in section_map.source_indices:
        if 0 <= si < len(all_sources):
            s = all_sources[si]
            url = s.get("url", "")
            if url and url not in seen:
                seen.add(url)
                title = s.get("title", "Source")
                lines.append(f"- {title} — {url}")
    return "\n".join(lines) if lines else ""
