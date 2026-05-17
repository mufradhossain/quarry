"""Shared async Groq client with rate-limit backoff for DAG agents.

Uses the same BASE_URL / API_KEY from .env as the rest of the system.
OpenAI-compatible — works with Groq, Ollama, or any compatible provider.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random

from openai import AsyncOpenAI

from research_agent.dag.registry import GROQ_MODELS, REASONING_EFFORT, AgentRole

logger = logging.getLogger(__name__)

# Lazy singleton — created on first use so .env is already loaded
_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            base_url=os.getenv("BASE_URL", "https://api.groq.com/openai/v1"),
            api_key=os.getenv("API_KEY", ""),
        )
    return _client


async def groq_call(
    role: AgentRole,
    messages: list[dict],
    *,
    response_format: dict | None = None,
    tools: list[dict] | None = None,
    extra_params: dict | None = None,
    max_retries: int = 4,
    max_tokens: int = 4096,
) -> str:
    """Call the Groq API for a given agent role.

    Returns the text content of the model's response.
    Handles 429 rate limits with exponential backoff + jitter.
    """
    client = _get_client()
    model = GROQ_MODELS[role]
    effort = REASONING_EFFORT.get(role)

    params: dict = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": max_tokens,
    }
    if effort:
        params["reasoning_effort"] = effort
    if response_format:
        params["response_format"] = response_format
    if tools:
        params["tools"] = tools
        params.pop("response_format", None)  # mutually exclusive on Groq
    if extra_params:
        params.update(extra_params)

    for attempt in range(max_retries):
        try:
            resp = await client.chat.completions.create(**params)
            return resp.choices[0].message.content
        except Exception as e:
            if "429" in str(e) and attempt < max_retries - 1:
                wait = (2**attempt) + random.uniform(0, 1)
                logger.warning(
                    "Rate limited on %s, retrying in %.1fs", model, wait
                )
                await asyncio.sleep(wait)
            else:
                raise
