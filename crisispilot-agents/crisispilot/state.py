"""LangGraph state for one incident thread.

Pydantic models are stored as plain dicts so the state is checkpoint-safe
(JSON-serialisable) with both the in-memory and SQLite checkpointers. The
``audit`` list uses the ``operator.add`` reducer so every node appends its
own entries without overwriting earlier ones.
"""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict


class CrisisState(TypedDict, total=False):
    report: dict
    triage: dict
    verification: dict
    plan: dict
    operator_decision: dict | None
    review_decision: dict | None
    dispatch: dict | None
    status: str
    # Name of the real LLM model actually used for this incident, so the
    # audit trail shows exactly which model produced the agent outputs.
    llm_model: str
    audit: Annotated[list[dict], operator.add]
