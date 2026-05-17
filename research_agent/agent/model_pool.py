"""Round-robin multi-model pool with retry logic and 429 fallback."""

import asyncio
import logging
import time
from dataclasses import dataclass, field

from openai import APIStatusError, OpenAI

from research_agent.core.tracer import trace, get_session

logger = logging.getLogger(__name__)

COOLDOWN_SECONDS = 5.0


@dataclass
class ModelStats:
    """Per-model health tracking."""

    name: str
    request_count: int = 0
    error_count: int = 0
    last_429_at: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def is_cooling_down(self) -> bool:
        return (time.monotonic() - self.last_429_at) < COOLDOWN_SECONDS


class ModelPool:
    """Round-robin model selection with per-model health and retry logic.

    Behaviours:
        - 429 from model A -> immediately try model B (no waiting)
        - 429 from ALL models -> exponential backoff, then retry
        - Server errors (5xx) -> retry with short backoff
        - Tool validation errors -> re-raise (not transient)
        - Max retries exhausted -> propagate last exception
    """

    def __init__(
        self,
        client: OpenAI,
        models: list[str],
        max_retries: int = 5,
        base_delay: float = 1.0,
    ):
        if not models:
            raise ValueError("ModelPool requires at least one model")
        self.client = client
        self.models = models
        self.max_retries = max_retries
        self.base_delay = base_delay
        self._index = 0
        self._lock = asyncio.Lock()
        self._stats: dict[str, ModelStats] = {
            m: ModelStats(name=m) for m in models
        }

    async def _next_model(self, avoid: str | None = None) -> str:
        """Pick the next model via round-robin, skipping cooling-down models."""
        async with self._lock:
            return self._pick_model(avoid)

    def _next_model_sync(self) -> str:
        """Synchronous version for CLI mode."""
        return self._pick_model(None)

    def _pick_model(self, avoid: str | None) -> str:
        """Pick next model via round-robin, skipping cooling-down models."""
        tried = set()
        for _ in range(len(self.models)):
            model = self.models[self._index % len(self.models)]
            self._index += 1
            if model == avoid and len(self.models) > 1:
                continue
            if self._stats[model].is_cooling_down and len(tried) < len(self.models):
                tried.add(model)
                continue
            return model
        # All cooling — just return the next one anyway
        model = self.models[self._index % len(self.models)]
        self._index += 1
        return model

    async def call(self, **kwargs) -> object:
        """Call the LLM with automatic model rotation and retry.

        Kwargs are forwarded to client.chat.completions.create() minus 'model'.
        Returns the ChatCompletion response.
        """
        last_exc = None
        attempted_models: set[str] = set()

        for attempt in range(self.max_retries):
            model = await self._next_model(
                avoid=last_exc_model(last_exc) if attempt > 0 else None,
            )
            attempted_models.add(model)

            try:
                call_start = time.monotonic()
                response = await asyncio.to_thread(
                    self.client.chat.completions.create,
                    model=model,
                    **kwargs,
                )
                call_ms = int((time.monotonic() - call_start) * 1000)
                self._stats[model].request_count += 1
                # Track token usage
                prompt_tokens = 0
                completion_tokens = 0
                if response.usage:
                    prompt_tokens = response.usage.prompt_tokens or 0
                    completion_tokens = response.usage.completion_tokens or 0
                    self._stats[model].prompt_tokens += prompt_tokens
                    self._stats[model].completion_tokens += completion_tokens
                trace(
                    "model_pool", "llm_call",
                    model=model, duration_ms=call_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    finish_reason=response.choices[0].finish_reason if response.choices else None,
                    has_tools=bool(kwargs.get("tools")),
                )
                return response

            except APIStatusError as e:
                self._stats[model].error_count += 1

                # Tool validation errors are not transient
                if "tool call validation" in str(e).lower():
                    raise

                if e.status_code == 429:
                    logger.warning("429 from %s, rotating model", model)
                    self._stats[model].last_429_at = time.monotonic()
                    trace("model_pool", "rate_limited", model=model, status_code=429)

                    # If we haven't tried all models yet, try next immediately
                    if len(attempted_models) < len(self.models):
                        continue

                    # All models returned 429 — exponential backoff
                    delay = min(self.base_delay * (2 ** (attempt // len(self.models))), 30)
                    logger.warning("All models rate-limited, waiting %.1fs", delay)
                    await asyncio.sleep(delay)
                    attempted_models.clear()
                    continue

                if e.status_code >= 500:
                    delay = min(self.base_delay * (2 ** attempt), 30)
                    logger.warning("Server error %d from %s, retrying in %.1fs", e.status_code, model, delay)
                    trace("model_pool", "server_error", model=model, status_code=e.status_code, retry_in=delay)
                    await asyncio.sleep(delay)
                    continue

                # Other client errors — re-raise
                raise

            except Exception as e:
                self._stats[model].error_count += 1
                # Check for tool validation in non-API errors too
                if "tool call validation" in str(e).lower():
                    trace("model_pool", "tool_validation_error", model=model, error=str(e)[:200])
                    raise
                last_exc = e
                delay = min(self.base_delay * (2 ** attempt), 30)
                logger.warning("Error from %s: %s, retrying in %.1fs", model, str(e)[:200], delay)
                trace("model_pool", "retry", model=model, error=str(e)[:200], retry_in=delay, attempt=attempt+1)
                await asyncio.sleep(delay)
                continue

        # All retries exhausted
        if last_exc:
            raise last_exc
        raise RuntimeError(f"All {self.max_retries} retries exhausted")

    def get_stats(self) -> dict:
        """Return stats for /api/stats monitoring."""
        return {
            "models": {
                m: {
                    "name": s.name,
                    "requests": s.request_count,
                    "errors": s.error_count,
                    "cooling_down": s.is_cooling_down,
                    "prompt_tokens": s.prompt_tokens,
                    "completion_tokens": s.completion_tokens,
                }
                for m, s in self._stats.items()
            },
            "total_requests": sum(s.request_count for s in self._stats.values()),
            "total_errors": sum(s.error_count for s in self._stats.values()),
            "total_prompt_tokens": sum(s.prompt_tokens for s in self._stats.values()),
            "total_completion_tokens": sum(s.completion_tokens for s in self._stats.values()),
            "total_tokens": sum(s.prompt_tokens + s.completion_tokens for s in self._stats.values()),
        }


def last_exc_model(exc: Exception | None) -> str | None:
    """Helper — not used for routing, just for avoid hint."""
    return None  # Model is tracked via _next_model rotation
