"""CrisisPilot: multi-agent disaster-response system built on LangGraph.

Agents collect -> verify -> plan -> a HUMAN operator decides -> alert.
No alert is dispatched without explicit operator approval.

Team project by Team Beacon Builders (Pak Angels Generative AI Hackathon,
3rd place among 200+ teams). This package is the professional rebuild: it adds
deterministic evidence verification and a human approval gate that the
original hackathon prototype lacked.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
