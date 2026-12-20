"""Live LLM access for CrisisPilot agents.

The product runs against the real Groq API only. There is deliberately no
mock/demo mode in this module: if ``GROQ_API_KEY`` is not configured,
:func:`get_llm` raises :class:`SetupError` with exact setup instructions
instead of silently falling back to anything. (Tests inject their own fake
through ``build_graph(llm=...)``; that fake lives in the test suite, not in
the product code.)

All agent calls use structured output bound to a Pydantic schema — no manual
text parsing anywhere.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from crisispilot.config import Settings

SETUP_INSTRUCTIONS = (
    "GROQ_API_KEY is not configured, so CrisisPilot cannot run its live agents.\n"
    "To fix this (about 2 minutes):\n"
    "  1. Get a free API key from https://console.groq.com (API Keys section).\n"
    "  2. In the crisispilot-agents/ project root, copy .env.example to .env "
    "(or create .env).\n"
    "  3. Put this line in that .env file:  GROQ_API_KEY=<your key>\n"
    "  4. Re-run. CrisisPilot reads .env automatically; never commit it."
)


class SetupError(RuntimeError):
    """Raised when required live configuration (the Groq key) is missing."""


class LLMError(RuntimeError):
    """Raised when a live LLM call fails or returns an unusable result."""


@runtime_checkable
class StructuredLLM(Protocol):
    """Interface every agent depends on.

    ``model`` is the name of the real model actually used; it is recorded in
    state/audit so every run shows which model produced its outputs.
    """

    model: str

    def invoke_structured(self, schema: type[BaseModel], system: str, user: str) -> BaseModel:
        """Return one ``schema`` instance produced by the model."""
        ...


class GroqStructuredLLM:
    """Structured-output LLM backed by the live Groq API (ChatGroq)."""

    def __init__(self, settings: Settings) -> None:
        if not settings.groq_api_key:
            raise SetupError(SETUP_INSTRUCTIONS)
        self._settings = settings
        self.model = settings.groq_model
        self._client = None  # built lazily on first call

    def _get_client(self):
        if self._client is None:
            try:
                from langchain_groq import ChatGroq

                self._client = ChatGroq(
                    model=self._settings.groq_model,
                    temperature=self._settings.llm_temperature,
                    timeout=self._settings.llm_timeout_seconds,
                    max_retries=self._settings.llm_max_retries,
                    api_key=self._settings.groq_api_key,
                )
            except Exception as exc:  # construction/config errors
                raise LLMError(f"Could not initialise the Groq client: {exc}") from exc
        return self._client

    def invoke_structured(self, schema: type[BaseModel], system: str, user: str) -> BaseModel:
        client = self._get_client()
        try:
            structured = client.with_structured_output(schema)
            result = structured.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        except Exception as exc:
            raise LLMError(
                f"Groq call failed for {schema.__name__} (model {self.model}): {exc}"
            ) from exc
        if isinstance(result, schema):
            return result
        try:
            return schema.model_validate(result)
        except Exception as exc:
            raise LLMError(f"Groq returned an unusable {schema.__name__} result: {exc}") from exc


def get_llm(settings: Settings) -> StructuredLLM:
    """Return the live Groq LLM, or raise SetupError with instructions."""
    if not settings.groq_api_key:
        raise SetupError(SETUP_INSTRUCTIONS)
    return GroqStructuredLLM(settings)
