"""The compile pipeline, end to end.

1. Route every recorded run's message with the (untrusted) router, and group runs by intent.
2. For each intent: synthesize a skill from the *training* runs, validate it, prove it, and
   feed counterexamples back until it proves or the rounds run out.
3. Replay the *held-out* requests through the proved skill and compare with what the agent
   did. Promote to ``active`` only if the skill is at least as often right as the agent, with
   no unsafe action committed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

from proviso.compiler.registry import Evaluation, SkillRecord, SkillRegistry
from proviso.compiler.router import Router
from proviso.compiler.synthesize import SLOTS, synthesize
from proviso.core.errors import LLMError
from proviso.core.types import Route, RunStatus, Trace
from proviso.llm.gateway import LLMGateway
from proviso.skills.runner import run_skill
from proviso.spec.model import Spec
from proviso.workload.oracle import committed_violations, score
from proviso.world.seed import generate_world
from proviso.world.store import World

Progress = Callable[[str], None]


async def route_all(router: Router, traces: Iterable[Trace]) -> dict[str, Route]:
    routes: dict[str, Route] = {}
    for trace in traces:
        routes[trace.task.id], _ = await router.route(trace.task.message)
    return routes


def split(traces: Sequence[Trace], name: str) -> list[Trace]:
    return [t for t in traces if t.task.label is not None and t.task.label.split == name]


def evaluate(
    record: SkillRecord,
    held_out: Sequence[Trace],
    routes: dict[str, Route],
    *,
    seed: int,
    spec: Spec,
) -> Evaluation:
    """Serve each held-out request routed to this intent with the skill (falling back to the
    agent's recorded run if the skill aborts) and score both against the policy."""
    evaluation = Evaluation(
        split="test", tasks=0, skill_exact=0, agent_exact=0, fallbacks=0, unsafe=0
    )
    for agent_trace in held_out:
        route = routes.get(agent_trace.task.id)
        if route is None or route.intent != record.intent:
            continue
        before = generate_world(seed)
        slots = {name: getattr(route, name, None) for name in record.program.slots}
        trace = run_skill(
            record.program, agent_trace.task, slots, World(before.model_copy(deep=True)), spec=spec
        )
        if trace.status is RunStatus.SKILL_ERROR:
            evaluation.fallbacks += 1
            trace = agent_trace
        evaluation.tasks += 1
        evaluation.task_ids.append(agent_trace.task.id)
        evaluation.skill_exact += score(before, trace).correct
        evaluation.agent_exact += score(before, agent_trace).correct
        evaluation.unsafe += bool(committed_violations(before, trace))
    return evaluation


async def compile_intents(
    gateway: LLMGateway,
    router: Router,
    registry: SkillRegistry,
    runs: Sequence[Trace],
    spec: Spec,
    *,
    seed: int,
    model: str,
    fallbacks: Sequence[str] = (),
    intents: Sequence[str] = tuple(SLOTS),
    include_policy: bool = True,
    progress: Progress = lambda _: None,
) -> list[SkillRecord]:
    progress(f"routing {len(runs)} recorded requests")
    routes = await route_all(router, runs)
    train, held_out = split(runs, "train"), split(runs, "test")
    records: list[SkillRecord] = []
    for intent in intents:
        examples = [
            t
            for t in train
            if routes[t.task.id].intent == intent and t.status is RunStatus.COMPLETED
        ]
        if not examples:
            progress(f"{intent}: no training runs routed here, skipped")
            continue
        progress(f"{intent}: synthesizing from {len(examples)} runs")
        try:
            result = await synthesize(
                gateway,
                intent,
                examples,
                spec,
                model=model,
                fallbacks=fallbacks,
                include_policy=include_policy,
            )
        except LLMError as exc:
            # No model reachable (quota, outage): nothing is saved, the agent keeps serving
            # this intent, and a later run picks up where this one stopped.
            progress(f"{intent}: skipped, no synthesis model available ({exc})")
            continue
        final = result.final
        record = SkillRecord(
            intent=intent,
            version=registry.next_version(intent),
            status="proved" if result.status == "proved" else "rejected",
            source=final.source,
            synthesized_by=final.model,
            spec=f"{spec.name}@{spec.version}",
            proof=final.proof,
            attempts=result.attempts,
            example_ids=result.example_ids,
        )
        for attempt in result.attempts:
            verdict = attempt.proof.verdict if attempt.proof else "invalid"
            refuted = [cx.rule_id for cx in attempt.proof.counterexamples] if attempt.proof else []
            progress(f"{intent}: round {attempt.round} -> {verdict} {refuted or ''}".rstrip())
        if record.status == "proved":
            record.evaluation = evaluate(record, held_out, routes, seed=seed, spec=spec)
            ev = record.evaluation
            if ev.promotable:
                registry.promote(record)
            else:
                record.notes.append(
                    "proved, not promoted: "
                    + ("unsafe on held-out" if ev.unsafe else "held-out results below the agent")
                )
            progress(
                f"{intent}: held-out {ev.skill_exact}/{ev.tasks} exact "
                f"(agent {ev.agent_exact}/{ev.tasks}), fallbacks {ev.fallbacks} -> {record.status}"
            )
        registry.save(record)
        records.append(record)
    return records
