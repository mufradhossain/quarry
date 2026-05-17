"""Agent sub-package — ResearchAgent, Subagent, CitationAgent, SynthesizerAgent, ModelPool, prompts."""

from research_agent.config import OUTPUT_DIR
from research_agent.agent.agent import ResearchAgent
from research_agent.agent.subagent import Subagent, SubagentResult, CitationAgent
from research_agent.agent.synthesizer import SynthesizerAgent
from research_agent.agent.model_pool import ModelPool
from research_agent.agent.prompts import (
    get_prompt_for_state, build_execution_prompt,
    get_initial_queries_prompt, get_followup_queries_prompt,
    get_report_writing_prompt, get_report_polish_prompt, get_subagent_prompt,
    get_citation_prompt,
)

__all__ = [
    "ResearchAgent", "OUTPUT_DIR",
    "Subagent", "SubagentResult", "CitationAgent",
    "SynthesizerAgent",
    "ModelPool",
    "get_prompt_for_state", "build_execution_prompt",
    "get_initial_queries_prompt", "get_followup_queries_prompt",
    "get_report_writing_prompt", "get_report_polish_prompt",
    "get_subagent_prompt", "get_citation_prompt",
]
