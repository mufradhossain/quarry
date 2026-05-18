"""Research Agent configuration.

Centralizes all environment-variable-driven settings into a single
`ResearchConfig` dataclass so that the rest of the codebase never
touches `os.getenv` directly.
"""

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import certifi
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# ── One-time env bootstrap ────────────────────────────────────────────────────

# Fix broken SSL_CERT_FILE in some conda envs
if "SSL_CERT_FILE" in os.environ:
    if not Path(os.environ["SSL_CERT_FILE"]).exists():
        os.environ["SSL_CERT_FILE"] = certifi.where()

load_dotenv(Path(__file__).parent.parent / ".env")

# ── Constants ─────────────────────────────────────────────────────────────────

OUTPUT_DIR = Path(__file__).parent.parent / "output"


# ── Config dataclass ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ResearchConfig:
    """Immutable configuration loaded once from the environment."""

    # API connection
    base_url: str = "http://localhost:11434/v1"
    api_key: str = "ollama"
    model: str = "huihui_ai/qwen3.5-abliterated:9b"
    report_model: str = ""  # Empty = use same model as research

    # Multi-agent orchestration
    target_searches: int = 250
    max_rounds: int = 15
    queries_per_round: int = 5
    subagent_max_steps: int = 20
    min_searches_per_sa: int = 4
    max_parallel_tools: int = 3

    # Retry / resilience
    api_retry_attempts: int = 5
    api_retry_base_delay: float = 1.0

    # Report writing
    report_max_tokens: int = 32768

    # Chat loop
    max_steps: int = 80

    # DAG orchestration (feature flag — decision #4: default off)
    use_dag: bool = False

    # Research depth presets
    RESEARCH_PRESETS = {
        "quick": {"target_searches": 10, "max_rounds": 3},
        "regular": {"target_searches": 30, "max_rounds": 8},
        "deep": {"target_searches": 60, "max_rounds": 15},
    }

    @classmethod
    def from_env(cls) -> "ResearchConfig":
        """Build a config instance from environment variables."""
        cfg = cls(
            base_url=os.getenv("BASE_URL", "http://localhost:11434/v1"),
            api_key=os.getenv("API_KEY", "ollama"),
            model=os.getenv("MODEL", "huihui_ai/qwen3.5-abliterated:9b"),
            report_model=os.getenv("REPORT_MODEL", ""),
            target_searches=int(os.getenv("TARGET_SEARCHES", "250")),
            max_rounds=int(os.getenv("MAX_ROUNDS", "15")),
            queries_per_round=int(os.getenv("QUERIES_PER_ROUND", "5")),
            subagent_max_steps=int(os.getenv("SUBAGENT_MAX_STEPS", "20")),
            min_searches_per_sa=int(os.getenv("MIN_SEARCHES_PER_SA", "4")),
            max_parallel_tools=int(os.getenv("MAX_PARALLEL_TOOLS", "3")),
            api_retry_attempts=int(os.getenv("API_RETRY_ATTEMPTS", "5")),
            api_retry_base_delay=float(os.getenv("API_RETRY_BASE_DELAY", "1")),
            report_max_tokens=int(os.getenv("REPORT_MAX_TOKENS", "32768")),
            max_steps=int(os.getenv("MAX_STEPS", "80")),
            use_dag=os.getenv("USE_DAG", "false").lower() in ("true", "1", "yes"),
        )
        logger.info(
            "Config loaded: model=%s report_model=%s target_searches=%d",
            cfg.model, cfg.report_model or "(same as model)", cfg.target_searches,
        )
        return cfg
