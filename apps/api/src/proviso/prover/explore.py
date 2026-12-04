"""Enumerate every path through a skill by re-running the interpreter with branch decisions.

Skills have no loops, so the tree of branch decisions is finite. Each run follows a prefix of
decisions; the first time it meets a branch whose both sides are feasible it goes True and
records the fork, and the explorer later re-runs with that decision flipped. Infeasible sides
(for example, "the order is missing" right after the skill checked it exists) are pruned by
the solver, so only real paths are kept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import z3

from proviso.prover.symbolic import (
    Opt,
    PathState,
    ProverUnsupported,
    SymbolicDomain,
    SymbolicWorld,
)
from proviso.skills.interpreter import Interpreter, SkillError
from proviso.skills.language import REQUESTER, SkillProgram
from proviso.spec.model import Action
from proviso.world.tools import REGISTRY, ToolSpec

MAX_PATHS = 512


@dataclass
class Path:
    index: int
    conditions: list[Any]
    actions: list[Action]
    outcome: Literal["reply", "abort"]
    abort_reason: str | None = None
    reads: list[str] = field(default_factory=list)


@dataclass
class Exploration:
    world: SymbolicWorld
    slots: dict[str, Opt]
    paths: list[Path]


def explore(
    program: SkillProgram,
    *,
    registry: dict[str, ToolSpec] | None = None,
    max_paths: int = MAX_PATHS,
) -> Exploration:
    world = SymbolicWorld()
    slots = {
        name: Opt(z3.Bool(f"slot_{name}_is_null"), z3.String(f"slot_{name}"))
        for name in program.slots
    }
    arguments: dict[str, Any] = {REQUESTER: world.requester, **slots}
    solver = z3.Solver()
    solver.set("timeout", 5_000)
    tools = dict(registry or REGISTRY)

    paths: list[Path] = []
    pending: list[list[bool]] = [[]]
    while pending:
        prefix = pending.pop()
        state = PathState(prefix, world, solver)
        domain = SymbolicDomain(world, state, tools)
        outcome: Literal["reply", "abort"] = "reply"
        reason = None
        try:
            value = Interpreter(program, domain).run(arguments)
            domain.require_reply(value)
        except SkillError as exc:
            outcome, reason = "abort", str(exc)
        for index in state.forks:
            pending.append([*state.taken[:index], False])
        paths.append(
            Path(
                index=len(paths) + 1,
                conditions=list(state.conditions),
                actions=list(domain.actions),
                outcome=outcome,
                abort_reason=reason,
                reads=list(domain.reads),
            )
        )
        if len(paths) > max_paths:
            raise ProverUnsupported(f"more than {max_paths} paths")
    return Exploration(world=world, slots=slots, paths=paths)
