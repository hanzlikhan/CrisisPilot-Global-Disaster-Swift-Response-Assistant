"""Runtime configuration for CrisisPilot.

Live-first: the product runs against the real Groq API. There is no mock
mode in the product code; a missing ``GROQ_API_KEY`` is a clear setup error
(see :mod:`crisispilot.llm`), never a silent fallback.

Settings are read from environment variables and from a ``.env`` file in the
project root (``crisispilot-agents/.env``). Variable names match the field
names case-insensitively, e.g. ``GROQ_API_KEY``, ``WEBHOOK_URL``.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings (env / ``.env`` backed)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Live LLM (Groq) -------------------------------------------------
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    llm_temperature: float = 0.1
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2

    # --- Alert webhook (Discord-compatible) ------------------------------
    webhook_url: str | None = None
    # Dry-run is explicit opt-in only. Default is a real POST after approval.
    webhook_dry_run: bool = False

    # --- Live-news verification (Serper Google News) ---------------------
    # When set, verification queries live headlines for hazard + location
    # and counts independent corroborating sources in the rules. When
    # unset, verification is rules-only on the report's own evidence.
    serper_api_key: str | None = None
    serper_timeout_seconds: float = 8.0
    serper_max_retries: int = 1
    serper_max_results: int = 10

    # --- Persistence ------------------------------------------------------
    checkpoint_db: str | None = None  # sqlite path; None = in-memory
    audit_log_path: str = "audit_log.jsonl"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached)."""
    return Settings()
