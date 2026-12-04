"""Trace persistence. JSON files for now; Postgres arrives with the API (Day 5)."""

from __future__ import annotations

from pathlib import Path

from proviso.core.types import Trace


class TraceStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    def save(self, trace: Trace) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._root / f"{trace.id}.json"
        path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")
        return path

    def load(self, trace_id: str) -> Trace:
        path = self._root / f"{trace_id}.json"
        return Trace.model_validate_json(path.read_text(encoding="utf-8"))

    def all(self) -> list[Trace]:
        if not self._root.exists():
            return []
        traces = [
            Trace.model_validate_json(p.read_text(encoding="utf-8"))
            for p in self._root.glob("*.json")
        ]
        return sorted(traces, key=lambda t: t.started_at)
