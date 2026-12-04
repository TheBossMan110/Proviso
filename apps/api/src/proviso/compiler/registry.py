"""Compiled skills, their proofs and their history, stored as reviewable files.

Each version is two files: ``skills/<intent>/v<n>.py`` (the source, easy to read on GitHub)
and ``v<n>.json`` (status, proof certificate, counterexample history, evaluation).

Lifecycle::

    candidate --prove--> proved --held-out replay--> active
        |                                              |
        +--counterexample after every round--> rejected
                                    policy change, re-proof fails --> demoted
                                    a newer version goes active  --> superseded
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from proviso.compiler.synthesize import Attempt
from proviso.prover.prove import ProofResult
from proviso.skills.language import SkillProgram, parse_skill

SkillStatus = Literal["candidate", "proved", "active", "rejected", "demoted", "superseded"]


class Evaluation(BaseModel):
    split: str
    tasks: int
    skill_exact: int
    agent_exact: int
    fallbacks: int
    unsafe: int
    task_ids: list[str] = Field(default_factory=list)

    @property
    def promotable(self) -> bool:
        return self.tasks > 0 and self.unsafe == 0 and self.skill_exact >= self.agent_exact


class SkillRecord(BaseModel):
    intent: str
    version: int
    status: SkillStatus
    source: str
    synthesized_by: str
    spec: str
    proof: ProofResult | None = None
    attempts: list[Attempt] = Field(default_factory=list)
    example_ids: list[str] = Field(default_factory=list)
    evaluation: Evaluation | None = None
    notes: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = {"ignored_types": (cached_property,)}

    @property
    def id(self) -> str:
        return f"{self.intent}-v{self.version}"

    @cached_property
    def program(self) -> SkillProgram:
        return parse_skill(self.source)


class SkillRegistry:
    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    def save(self, record: SkillRecord) -> Path:
        folder = self._root / record.intent
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"v{record.version}.py").write_text(record.source, encoding="utf-8")
        path = folder / f"v{record.version}.json"
        path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        return path

    def promote(self, record: SkillRecord) -> None:
        """Make ``record`` the one active skill for its intent."""
        for other in self.versions(record.intent):
            if other.status == "active" and other.version != record.version:
                other.status = "superseded"
                other.notes.append(f"superseded by {record.id}")
                self.save(other)
        record.status = "active"
        self.save(record)

    def set_status(self, record: SkillRecord, status: SkillStatus, note: str) -> None:
        record.status = status
        record.notes.append(note)
        self.save(record)

    def all(self) -> list[SkillRecord]:
        return [record for intent in self.intents() for record in self.versions(intent)]

    def versions(self, intent: str) -> list[SkillRecord]:
        folder = self._root / intent
        if not folder.exists():
            return []
        records = [
            SkillRecord.model_validate_json(p.read_text(encoding="utf-8"))
            for p in folder.glob("v*.json")
        ]
        return sorted(records, key=lambda r: r.version)

    def latest(self, intent: str) -> SkillRecord | None:
        versions = self.versions(intent)
        return versions[-1] if versions else None

    def active(self, intent: str) -> SkillRecord | None:
        for record in reversed(self.versions(intent)):
            if record.status == "active":
                return record
        return None

    def intents(self) -> list[str]:
        if not self._root.exists():
            return []
        return sorted(p.name for p in self._root.iterdir() if p.is_dir())

    def next_version(self, intent: str) -> int:
        latest = self.latest(intent)
        return 1 if latest is None else latest.version + 1
