"""Shared async Groq client with rate-limit backoff for DAG agents.

Uses the same BASE_URL / API_KEY from .env as the rest of the system.
OpenAI-compatible — works with Groq, Ollama, or any compatible provider.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import threading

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


# ── Token tracking ──────────────────────────────────────────────────────────

_token_lock = threading.Lock()
_token_stats: dict[str, dict] = {}  # model_name -> {prompt, completion, requests, errors}


def _record_tokens(model: str, prompt_tokens: int, completion_tokens: int) -> None:
    with _token_lock:
        if model not in _token_stats:
            _token_stats[model] = {
                "prompt_tokens": 0, "completion_tokens": 0,
                "requests": 0, "errors": 0,
            }
        _token_stats[model]["prompt_tokens"] += prompt_tokens
        _token_stats[model]["completion_tokens"] += completion_tokens
        _token_stats[model]["requests"] += 1


def _record_error(model: str) -> None:
    with _token_lock:
        if model not in _token_stats:
            _token_stats[model] = {
                "prompt_tokens": 0, "completion_tokens": 0,
                "requests": 0, "errors": 0,
            }
        _token_stats[model]["errors"] += 1


def get_token_stats() -> dict[str, dict]:
    """Return a copy of per-model token usage stats."""
    with _token_lock:
        return {k: dict(v) for k, v in _token_stats.items()}


def reset_token_stats() -> None:
    """Clear all token stats."""
    with _token_lock:
        _token_stats.clear()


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
            # Track token usage
            if resp.usage:
                _record_tokens(model, resp.usage.prompt_tokens, resp.usage.completion_tokens)
            return resp.choices[0].message.content
        except Exception as e:
            _record_error(model)
            if "429" in str(e) and attempt < max_retries - 1:
                wait = (2**attempt) + random.uniform(0, 1)
                logger.warning(
                    "Rate limited on %s, retrying in %.1fs", model, wait
                )
                await asyncio.sleep(wait)
            else:
                raise
