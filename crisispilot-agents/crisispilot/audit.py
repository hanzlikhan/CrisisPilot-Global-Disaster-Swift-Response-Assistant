"""Append-only JSONL audit log for CrisisPilot.

Every graph node records what it did (actor, action, detail) so an operator
can reconstruct exactly how an incident was handled — in particular, that no
alert was dispatched without explicit human approval.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from crisispilot.schemas import AuditEntry

logger = logging.getLogger(__name__)


class AuditLog:
    """Thread-safe-enough JSON Lines audit sink.

    ``record`` appends one JSON object per line, creating parent
    directories as needed. ``read_all`` parses the file back into dicts,
    optionally filtered to a single incident thread.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(self, entry: AuditEntry) -> None:
        """Append ``entry`` as one JSON line. Creates directories if needed."""
        if hasattr(entry, "model_dump"):
            payload = entry.model_dump(mode="json")
        else:  # tolerate a plain dict from state
            payload = dict(entry)  # type: ignore[arg-type]
        line = json.dumps(payload, ensure_ascii=False, default=str)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def read_all(self, thread_id: str | None = None) -> list[dict]:
        """Return all audit entries (oldest first), optionally per thread.

        A missing file reads as an empty log. Blank or unparseable lines
        (e.g. a partial final line after a crash mid-append) are skipped
        with a warning rather than failing the whole read.
        """
        if not self.path.exists():
            return []
        entries: list[dict] = []
        with self._lock, self.path.open(encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, start=1):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    logger.warning("Skipping unparseable audit line %d in %s", lineno, self.path)
                    continue
                if not isinstance(entry, dict):
                    continue
                if thread_id is not None and entry.get("thread_id") != thread_id:
                    continue
                entries.append(entry)
        return entries
