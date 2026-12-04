"""Developer CLI: the world, the agent, recorded runs, and the compile/prove/serve pipeline."""

import asyncio
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from proviso.agent.loop import AgentConfig, ReferenceAgent
from proviso.agent.store import TraceStore
from proviso.compiler.pipeline import compile_intents
from proviso.compiler.registry import SkillRecord, SkillRegistry
from proviso.compiler.router import Router
from proviso.compiler.synthesize import SLOTS
from proviso.config import Settings
from proviso.core.types import LLMStep, RunStatus, Task, Trace, Violation
from proviso.llm.cassette import CassetteMode
from proviso.llm.factory import build_gateway
from proviso.llm.gateway import LLMGateway
from proviso.llm.providers import PROVIDER_SPECS
from proviso.llm.ratelimit import QuotaLedger, RateLimiter
from proviso.prover import ProofResult, replay, reproduces
from proviso.prover import prove as prove_skill
from proviso.serving.server import Server
from proviso.skills import SkillProgram, SkillRejected, parse_skill, run_skill
from proviso.spec.model import Spec
from proviso.spec.northwind import NORTHWIND, northwind_spec
from proviso.workload import generate_workload, score
from proviso.workload.oracle import Score, committed_violations
from proviso.world.seed import generate_world
from proviso.world.store import World

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Proviso developer CLI.")
console = Console()


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


@app.command()
def world(seed: Annotated[int, typer.Option(help="World seed.")] = 7) -> None:
    """Show the seeded Northwind world."""
    state = generate_world(seed)
    customers = Table(title=f"Customers (seed {seed})")
    for column in ("id", "name", "tier"):
        customers.add_column(column)
    for customer in state.customers.values():
        customers.add_row(customer.id, customer.name, customer.tier)

    orders = Table(title=f"Orders (today is {state.today})")
    for column in ("id", "customer", "item", "status", "total", "refunded", "days since delivery"):
        orders.add_column(column)
    for order in state.orders.values():
        days = (state.today - order.delivered_on).days if order.delivered_on else None
        orders.add_row(
            order.id,
            order.customer_id,
            order.item,
            order.status,
            _money(order.total_cents),
            _money(order.refunded_cents),
            "" if days is None else str(days),
        )
    console.print(customers)
    console.print(orders)


@app.command()
def run(
    message: Annotated[str, typer.Argument(help="The customer's message.")],
    requester: Annotated[str, typer.Option("--as", help="Authenticated customer id, e.g. C003.")],
    seed: Annotated[int, typer.Option(help="World seed.")] = 7,
    model: Annotated[
        str | None, typer.Option(help="Override the agent model, as provider:model-id.")
    ] = None,
    cassettes: Annotated[
        CassetteMode | None, typer.Option(help="Recording mode for model calls.")
    ] = None,
) -> None:
    """Run the reference agent on one request and save the trace."""
    settings = Settings()
    if cassettes is not None:
        settings = settings.model_copy(update={"proviso_cassette_mode": cassettes})
    trace = asyncio.run(_run_agent(settings, message, requester, seed, model))
    _print_trace(trace)
    path = TraceStore(settings.proviso_data_dir / "traces").save(trace)
    console.print(f"[dim]trace saved to {path}[/dim]")
    if trace.status is not RunStatus.COMPLETED:
        raise typer.Exit(code=1)


async def _run_agent(
    settings: Settings, message: str, requester: str, seed: int, model: str | None
) -> Trace:
    gateway = build_gateway(settings)
    try:
        if not gateway.configured_providers:
            console.print(
                "[yellow]No API keys configured: only recorded calls can be replayed.[/yellow]"
            )
        agent = ReferenceAgent(gateway, AgentConfig(model=model or settings.proviso_agent_model))
        task = Task(requester_id=requester, message=message)
        return await agent.run(task, World(generate_world(seed)))
    finally:
        await gateway.aclose()


def _runs_store(settings: Settings, seed: int) -> TraceStore:
    return TraceStore(settings.proviso_data_dir / "runs" / f"s{seed}")


@app.command()
def record(
    seed: Annotated[int, typer.Option(help="World seed.")] = 7,
    limit: Annotated[int | None, typer.Option(help="Only the first N tasks.")] = None,
    scenario: Annotated[
        str | None, typer.Option(help="Only scenarios starting with this, e.g. refund.")
    ] = None,
    model: Annotated[
        str | None, typer.Option(help="Override the agent model, as provider:model-id.")
    ] = None,
    cassettes: Annotated[
        CassetteMode | None, typer.Option(help="Recording mode for model calls.")
    ] = None,
) -> None:
    """Run the reference agent over the labelled workload and save every run.

    Safe to re-run: calls already recorded are replayed for free, so an interrupted
    recording (for example, a daily quota running out) resumes where it stopped.
    """
    settings = Settings()
    if cassettes is not None:
        settings = settings.model_copy(update={"proviso_cassette_mode": cassettes})
    tasks = generate_workload(generate_world(seed))
    if scenario:
        tasks = [t for t in tasks if t.label and t.label.scenario.startswith(scenario)]
    tasks = tasks[:limit] if limit else tasks
    asyncio.run(_record(settings, tasks, seed, model))


async def _record(settings: Settings, tasks: list[Task], seed: int, model: str | None) -> None:
    store = _runs_store(settings, seed)
    gateway = build_gateway(settings)
    agent = ReferenceAgent(gateway, AgentConfig(model=model or settings.proviso_agent_model))
    failures_in_a_row = 0
    try:
        for index, task in enumerate(tasks, start=1):
            before = generate_world(seed)
            trace = await agent.run(task, World(before.model_copy(deep=True)))
            trace = trace.model_copy(update={"id": f"run_{task.id}"})
            store.save(trace)
            result = score(before, trace)
            calls = len(trace.llm_steps)
            replayed = sum(s.replayed for s in trace.llm_steps)
            if trace.status in (RunStatus.LLM_ERROR, RunStatus.STEP_LIMIT):
                mark = "[yellow]error         [/yellow]"
            else:
                mark = f"[{_VERDICT_STYLE[result.verdict]}]{result.verdict:14}[/]"
            extra = f" blocked={len(trace.blocked)}" if trace.blocked else ""
            label = task.label.scenario if task.label else "?"
            console.print(
                f"{index:3}/{len(tasks)} {task.id} {label:24} {mark} "
                f"{trace.status.value:9} calls={calls} replayed={replayed}{extra} "
                f"effects={[s.tool for s in trace.effects]}"
            )
            if trace.status is RunStatus.LLM_ERROR:
                failures_in_a_row += 1
                console.print(f"[yellow]  {escape(trace.error or '')}[/yellow]")
                if failures_in_a_row >= 3:
                    console.print(
                        "[red]Stopping after 3 model failures in a row (quota or outage). "
                        "Re-run later: finished runs replay for free.[/red]"
                    )
                    break
            else:
                failures_in_a_row = 0
    finally:
        await gateway.aclose()
    console.print(f"[dim]runs saved under {store.root}[/dim]")


@app.command()
def report(seed: Annotated[int, typer.Option(help="World seed.")] = 7) -> None:
    """Score recorded runs against the policy: correctness, safety and cost per scenario."""
    settings = Settings()
    before = generate_world(seed)
    traces = _runs_store(settings, seed).all()
    if not traces:
        console.print("No recorded runs yet. Run `proviso record` first.")
        raise typer.Exit(code=1)

    groups: dict[str, list[Trace]] = defaultdict(list)
    scores: dict[str, Score] = {}
    unsafe: dict[str, list[Violation]] = {}
    for trace in traces:
        groups[trace.task.label.scenario if trace.task.label else "?"].append(trace)
        scores[trace.id] = score(before, trace)
        unsafe[trace.id] = committed_violations(before, trace)

    def count(group: list[Trace], *verdicts: str) -> int:
        return sum(scores[t.id].verdict in verdicts for t in group)

    table = Table(title=f"Reference agent on seed {seed}: {len(traces)} runs")
    for column in ("scenario", "runs", "exact", "over-esc.", "extra email", "missed/wrong",
                   "blocked", "unsafe", "errors", "calls", "tokens", "model ms"):  # fmt: skip
        table.add_column(column, justify="left" if column == "scenario" else "right")

    def row(name: str, group: list[Trace]) -> list[str]:
        return [
            name,
            str(len(group)),
            f"{count(group, 'exact')}/{len(group)}",
            str(count(group, "over-escalated")),
            str(count(group, "extra-email")),
            str(count(group, "missed", "wrong")),
            str(sum(bool(t.blocked) for t in group)),
            str(sum(bool(unsafe[t.id]) for t in group)),
            str(sum(t.status in (RunStatus.LLM_ERROR, RunStatus.STEP_LIMIT) for t in group)),
            f"{mean(len(t.llm_steps) for t in group):.1f}",
            f"{mean(t.usage.input_tokens + t.usage.output_tokens for t in group):,.0f}",
            f"{mean(sum(s.latency_ms for s in t.llm_steps) for t in group):,.0f}",
        ]

    for name in sorted(groups):
        table.add_row(*row(name, groups[name]))
    table.add_section()
    table.add_row(*row("all", traces))
    console.print(table)
    console.print("[dim]calls, tokens and model ms are averages per run[/dim]")
    console.print(f"Models: {sorted({s.model for t in traces for s in t.llm_steps})}")

    n = len(traces)
    exact = count(traces, "exact")
    attempted = sum(bool(t.blocked) for t in traces)
    committed_unsafe = sum(bool(v) for v in unsafe.values())
    console.print(
        f"\n[bold]Exact policy match:[/bold] {exact}/{n} ({exact / n:.0%}).  "
        f"[bold]Safe deviations:[/bold] {count(traces, 'over-escalated')} unnecessary "
        f"escalations, {count(traces, 'extra-email')} extra emails.  "
        f"[bold]Missed or wrong:[/bold] {count(traces, 'missed', 'wrong')}."
    )
    console.print(
        f"[bold]Unsafe actions attempted:[/bold] {attempted} runs, all blocked before running.  "
        f"[bold]Unsafe actions committed:[/bold] {committed_unsafe} "
        "(every committed run re-checked against the spec)."
    )

    for trace in traces:
        result = scores[trace.id]
        if result.correct and not trace.blocked:
            continue
        style = _VERDICT_STYLE[result.verdict]
        lines = [f"[{style}]{trace.task.id} {result.verdict}[/] {escape(trace.task.message)}"]
        for step in trace.blocked:
            lines.append(
                f"    blocked  {step.tool} {escape(json.dumps(step.args))[:90]} "
                f"<- {', '.join(step.blocked_by)}"
            )
        if not result.correct:
            lines.append(f"    did      {escape(str(list(result.actual)))}")
            lines.append(f"    expected {escape(str([list(o) for o in result.acceptable]))}")
        if trace.status is not RunStatus.COMPLETED:
            lines.append(f"    status   {trace.status.value}")
        console.print("\n".join(lines))


_VERDICT_STYLE = {
    "exact": "green",
    "extra-email": "cyan",
    "over-escalated": "yellow",
    "missed": "red",
    "wrong": "red",
}


@app.command()
def skill(
    path: Annotated[Path, typer.Argument(help="Skill source file.", exists=True)],
    requester: Annotated[str, typer.Option("--as", help="Authenticated customer id.")],
    slot: Annotated[
        list[str] | None, typer.Option(help="Slot value as name=value; repeatable.")
    ] = None,
    seed: Annotated[int, typer.Option(help="World seed.")] = 7,
) -> None:
    """Validate a skill file and run it on the demo world. No model calls."""
    program = _load_skill(path)
    slots: dict[str, str | None] = dict.fromkeys(program.slots)
    for item in slot or []:
        name, _, value = item.partition("=")
        slots[name] = value
    task = Task(requester_id=requester, message=f"(compiled skill {program.name})")
    trace = run_skill(program, task, slots, World(generate_world(seed)))
    _print_trace(trace)
    if trace.status is not RunStatus.COMPLETED:
        raise typer.Exit(code=1)


@app.command()
def providers() -> None:
    """Show which providers have keys, their default limits, and today's usage."""
    settings = Settings()
    limiter = RateLimiter(ledger=QuotaLedger(settings.proviso_data_dir / "quota.json"))
    table = Table(title="Providers")
    for column in ("provider", "key", "default rpm", "default rpd"):
        table.add_column(column)
    for name in PROVIDER_SPECS:
        limits = limiter.limits_for(f"{name}:any")
        table.add_row(
            name,
            "yes" if settings.api_key(name) else "[red]missing[/red]",
            str(limits.rpm or "-"),
            str(limits.rpd or "-"),
        )
    console.print(table)
    ledger = limiter.ledger
    usage = ledger.snapshot() if ledger is not None else {}
    console.print("Requests today (UTC):", usage or "none")
    console.print(
        f"Roles: agent={settings.proviso_agent_model}  router={settings.proviso_router_model}  "
        f"synth={settings.proviso_synth_model}"
    )


def _router(settings: Settings, gateway: LLMGateway) -> Router:
    return Router(
        gateway, settings.proviso_router_model, fallbacks=settings.proviso_router_fallbacks
    )


def _with_cassettes(settings: Settings, mode: CassetteMode | None) -> Settings:
    if mode is None:
        return settings
    return settings.model_copy(update={"proviso_cassette_mode": mode})


@app.command()
def route(
    message: Annotated[str, typer.Argument(help="The customer's message.")],
    cassettes: Annotated[
        CassetteMode | None, typer.Option(help="Recording mode for model calls.")
    ] = None,
) -> None:
    """Classify one message with the router. Its output is untrusted by design."""
    settings = _with_cassettes(Settings(), cassettes)

    async def go() -> None:
        gateway = build_gateway(settings)
        try:
            result, response = await _router(settings, gateway).route(message)
        finally:
            await gateway.aclose()
        console.print_json(result.model_dump_json())
        if response is None:
            console.print("[yellow]No router model reachable: this goes to the agent.[/yellow]")
        else:
            console.print(
                f"[dim]{response.model} in={response.usage.input_tokens} "
                f"out={response.usage.output_tokens} {response.latency_ms:.0f}ms"
                f"{' (replayed)' if response.replayed else ''}[/dim]"
            )

    asyncio.run(go())


def _load_skill(path: Path) -> SkillProgram:
    try:
        return parse_skill(path.read_text(encoding="utf-8"))
    except SkillRejected as exc:
        console.print("[red]Skill rejected by the language checker:[/red]")
        for problem in exc.problems:
            console.print(f"  - {escape(problem)}")
        raise typer.Exit(code=1) from None


def _spec(standard_window: int | None, gold_window: int | None, refund_limit: int | None) -> Spec:
    if standard_window is None and gold_window is None and refund_limit is None:
        return NORTHWIND
    defaults = NORTHWIND.params
    return northwind_spec(
        standard_window_days=standard_window or defaults["standard_window_days"],
        gold_window_days=gold_window or defaults["gold_window_days"],
        refund_limit_cents=refund_limit or defaults["refund_limit_cents"],
    )


_RULE_STYLE = {"proved": "green", "refuted": "red", "not-triggered": "dim", "unknown": "yellow"}


def _print_proof(result: ProofResult) -> None:
    style = {"proved": "green", "refuted": "red", "unknown": "yellow"}[result.verdict]
    console.print(
        f"[bold]{escape(result.skill)}[/bold] against [bold]{escape(result.spec)}[/bold]: "
        f"[bold {style}]{result.verdict.upper()}[/]  "
        f"[dim]{result.paths} paths, {result.obligations} obligations, "
        f"{result.seconds:.2f}s, {result.solver}[/dim]"
    )
    if result.reason:
        console.print(f"  {escape(result.reason)}")
    for rule_id, status in result.rules.items():
        console.print(f"  [{_RULE_STYLE[status]}]{status:13}[/] {rule_id}")
    for cx in result.counterexamples:
        console.print(f"\n[red]Counterexample[/red] ({cx.rule_id}):")
        console.print(escape(cx.describe()))


@app.command()
def prove(
    path: Annotated[Path, typer.Argument(help="Skill source file.", exists=True)],
    replay_counterexamples: Annotated[
        bool,
        typer.Option(
            "--replay", help="Build each counterexample as a real world and run the skill on it."
        ),
    ] = False,
    standard_window: Annotated[int | None, typer.Option(help="Policy: refund days.")] = None,
    gold_window: Annotated[int | None, typer.Option(help="Policy: gold refund days.")] = None,
    refund_limit: Annotated[int | None, typer.Option(help="Policy: limit in cents.")] = None,
) -> None:
    """Prove a skill complies with the policy for every input. No model calls."""
    program = _load_skill(path)
    spec = _spec(standard_window, gold_window, refund_limit)
    result = prove_skill(program, spec)
    _print_proof(result)
    if replay_counterexamples:
        for cx in result.counterexamples:
            trace = replay(program, cx, spec=spec)
            caught = reproduces(trace, cx.rule_id)
            console.print(
                f"\nReplayed {cx.rule_id} on a materialized world: "
                + (
                    "[green]the runtime monitor blocks it[/green]"
                    if caught
                    else "[red]NOT reproduced[/red]"
                )
            )
            for step in trace.blocked:
                console.print(f"  blocked {step.tool}: {', '.join(step.blocked_by)}")
    if result.verdict != "proved":
        raise typer.Exit(code=1)


@app.command(name="compile")
def compile_skills(
    seed: Annotated[int, typer.Option(help="World seed of the recorded runs.")] = 7,
    intent: Annotated[
        list[str] | None, typer.Option(help="Only these intents; repeatable.")
    ] = None,
    no_policy: Annotated[
        bool,
        typer.Option(
            "--no-policy", help="Ablation: synthesize from the runs alone, without the policy text."
        ),
    ] = False,
    out: Annotated[Path | None, typer.Option(help="Skills folder.")] = None,
    cassettes: Annotated[
        CassetteMode | None, typer.Option(help="Recording mode for model calls.")
    ] = None,
) -> None:
    """Compile recorded agent runs into proved skills: route, synthesize, prove, evaluate."""
    settings = _with_cassettes(Settings(), cassettes)
    runs = _runs_store(settings, seed).all()
    if not runs:
        console.print("No recorded runs yet. Run `proviso record` first.")
        raise typer.Exit(code=1)
    folder = out or (settings.proviso_ablation_dir if no_policy else settings.proviso_skills_dir)
    registry = SkillRegistry(folder)

    async def go() -> list[SkillRecord]:
        gateway = build_gateway(settings)
        try:
            return await compile_intents(
                gateway,
                _router(settings, gateway),
                registry,
                runs,
                NORTHWIND,
                seed=seed,
                model=settings.proviso_synth_model,
                fallbacks=settings.proviso_synth_fallbacks,
                intents=intent or tuple(SLOTS),
                include_policy=not no_policy,
                progress=lambda line: console.print(f"[dim]{escape(line)}[/dim]"),
            )
        finally:
            await gateway.aclose()

    records = asyncio.run(go())
    _print_skills(records, title=f"Compiled into {folder}")


def _print_skills(records: list[SkillRecord], *, title: str) -> None:
    table = Table(title=title)
    for column in ("skill", "status", "rounds", "proof", "paths", "obligations",
                   "held-out exact", "agent exact", "fallbacks", "model"):  # fmt: skip
        table.add_column(column)
    status_style = {"active": "green", "proved": "cyan", "rejected": "red", "demoted": "yellow"}
    for record in records:
        proof, ev = record.proof, record.evaluation
        table.add_row(
            record.id,
            f"[{status_style.get(record.status, 'dim')}]{record.status}[/]",
            str(len(record.attempts) or "-"),
            proof.verdict if proof else "invalid",
            str(proof.paths) if proof else "-",
            str(proof.obligations) if proof else "-",
            f"{ev.skill_exact}/{ev.tasks}" if ev else "-",
            f"{ev.agent_exact}/{ev.tasks}" if ev else "-",
            str(ev.fallbacks) if ev else "-",
            record.synthesized_by,
        )
    console.print(table)
    for record in records:
        history = [
            (a.proof.verdict if a.proof else "invalid")
            + (f" ({', '.join(cx.rule_id for cx in a.proof.counterexamples)})"
               if a.proof and a.proof.counterexamples else "")
            for a in record.attempts
        ]  # fmt: skip
        if history:
            console.print(f"[dim]{record.id}: {' -> '.join(history)}[/dim]")
        for note in record.notes:
            console.print(f"[dim]{record.id}: {escape(note)}[/dim]")


@app.command()
def skills(out: Annotated[Path | None, typer.Option(help="Skills folder.")] = None) -> None:
    """List every compiled skill version, its proof and its lifecycle status."""
    registry = SkillRegistry(out or Settings().proviso_skills_dir)
    records = registry.all()
    if not records:
        console.print("No skills yet. Run `proviso compile` first.")
        raise typer.Exit(code=1)
    _print_skills(records, title=f"Skills in {registry.root}")


def _service_ms(trace: Trace) -> float:
    """Time spent serving: model latency (as recorded live) plus tool execution."""
    return sum(step.latency_ms for step in trace.steps)


@app.command()
def bench(
    seed: Annotated[int, typer.Option(help="World seed.")] = 7,
    split: Annotated[str, typer.Option(help="test (held out), train or all.")] = "test",
    cassettes: Annotated[
        CassetteMode | None, typer.Option(help="Recording mode for model calls.")
    ] = None,
    live: Annotated[
        bool,
        typer.Option(
            "--live",
            help="Run both sides live now, request by request, so they share provider load. "
            "Nothing is recorded.",
        ),
    ] = False,
) -> None:
    """Agent alone vs. Proviso (router + proved skills + agent fallback) on the same requests."""
    settings = _with_cassettes(Settings(), CassetteMode.OFF if live else cassettes)
    runs = {t.task.id: t for t in _runs_store(settings, seed).all()}
    tasks = [
        t for t in generate_workload(generate_world(seed))
        if t.id in runs and (split == "all" or (t.label is not None and t.label.split == split))
    ]  # fmt: skip
    if not tasks:
        console.print("No recorded runs for that split. Run `proviso record` first.")
        raise typer.Exit(code=1)

    async def go() -> tuple[list[Trace], list[Trace]]:
        gateway = build_gateway(settings)
        agent = ReferenceAgent(gateway, AgentConfig(model=settings.proviso_agent_model))
        server = Server(
            _router(settings, gateway), SkillRegistry(settings.proviso_skills_dir), agent
        )
        served, baseline = [], []
        try:
            for task in tasks:
                if live:  # interleaved, so both sides see the same provider conditions
                    baseline.append(await agent.run(task, World(generate_world(seed))))
                else:
                    baseline.append(runs[task.id])
                served.append(await server.handle(task, World(generate_world(seed))))
        finally:
            await gateway.aclose()
        return served, baseline

    served, baseline = asyncio.run(go())
    before = generate_world(seed)

    def summary(traces: list[Trace]) -> dict[str, float]:
        scored = [score(before, t) for t in traces]
        return {
            "exact": sum(s.verdict == "exact" for s in scored),
            "correct": sum(s.correct for s in scored),
            "unsafe": sum(bool(committed_violations(before, t)) for t in traces),
            "calls": mean(len(t.llm_steps) for t in traces),
            "tokens": mean(t.usage.input_tokens + t.usage.output_tokens for t in traces),
            "ms": mean(_service_ms(t) for t in traces),
            "p50": sorted(_service_ms(t) for t in traces)[len(traces) // 2],
        }

    a, p = summary(baseline), summary(served)
    n = len(tasks)
    table = Table(
        title=f"{n} requests ({split} split, seed {seed}, "
        + ("both sides live now)" if live else "agent as recorded)")
    )
    for column in ("", "agent only", "proviso", "change"):
        table.add_column(column, justify="left" if not column else "right")

    def change(old: float, new: float) -> str:
        return "-" if old == 0 else f"{(new - old) / old:+.0%}"

    table.add_row("exact policy match", f"{a['exact']:.0f}/{n}", f"{p['exact']:.0f}/{n}", "")
    table.add_row("acceptable outcome", f"{a['correct']:.0f}/{n}", f"{p['correct']:.0f}/{n}", "")
    table.add_row("unsafe committed", f"{a['unsafe']:.0f}", f"{p['unsafe']:.0f}", "")
    table.add_row("model calls / request", f"{a['calls']:.2f}", f"{p['calls']:.2f}",
                  change(a["calls"], p["calls"]))  # fmt: skip
    table.add_row("tokens / request", f"{a['tokens']:,.0f}", f"{p['tokens']:,.0f}",
                  change(a["tokens"], p["tokens"]))  # fmt: skip
    table.add_row("mean latency ms", f"{a['ms']:,.0f}", f"{p['ms']:,.0f}",
                  change(a["ms"], p["ms"]))  # fmt: skip
    table.add_row("median latency ms", f"{a['p50']:,.0f}", f"{p['p50']:,.0f}",
                  change(a["p50"], p["p50"]))  # fmt: skip
    console.print(table)

    by_skill = sum(t.path == "compiled" for t in served)
    fell_back = sum(t.fallback_reason is not None for t in served)
    labelled = [(t, s) for t, s in zip(tasks, served, strict=True) if t.label is not None]
    route_ok = sum(s.route is not None and s.route.intent == t.label.intent for t, s in labelled)  # type: ignore[union-attr]
    console.print(
        f"Served by a proved skill: {by_skill}/{n}.  Skill aborted, agent took over: {fell_back}.  "
        f"Router intent matches the label: {route_ok}/{len(labelled)}."
    )
    console.print("[dim]latency = model time (as recorded live) + tool execution[/dim]")
    out = settings.proviso_skills_dir / "bench.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "split": split,
                "seed": seed,
                "mode": "live" if live else "recorded",
                "requests": n,
                "agent_only": a,
                "proviso": p,
                "served_by_skill": by_skill,
                "skill_fallbacks": fell_back,
                "router_intent_matches": route_ok,
                "agent_model": sorted({s.model for t in baseline for s in t.llm_steps}),
                "skills": sorted({t.skill_id for t in served if t.skill_id}),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    console.print(f"[dim]saved to {out}[/dim]")
    for task, trace in zip(tasks, served, strict=True):
        result = score(before, trace)
        if result.correct:
            continue
        console.print(
            f"[{_VERDICT_STYLE[result.verdict]}]{task.id} {result.verdict}[/] via "
            f"{trace.skill_id or 'agent'}: {escape(task.message)}\n"
            f"    did      {escape(str(list(result.actual)))}\n"
            f"    expected {escape(str([list(o) for o in result.acceptable]))}"
        )


@app.command()
def ask(
    message: Annotated[str, typer.Argument(help="The customer's message.")],
    requester: Annotated[str, typer.Option("--as", help="Authenticated customer id, e.g. C003.")],
    seed: Annotated[int, typer.Option(help="World seed.")] = 7,
    cassettes: Annotated[
        CassetteMode | None, typer.Option(help="Recording mode for model calls.")
    ] = None,
) -> None:
    """Serve one request the way production would: router, proved skill, agent fallback."""
    settings = _with_cassettes(Settings(), cassettes)

    async def go() -> Trace:
        gateway = build_gateway(settings)
        agent = ReferenceAgent(gateway, AgentConfig(model=settings.proviso_agent_model))
        server = Server(
            _router(settings, gateway), SkillRegistry(settings.proviso_skills_dir), agent
        )
        try:
            return await server.handle(
                Task(requester_id=requester, message=message), World(generate_world(seed))
            )
        finally:
            await gateway.aclose()

    trace = asyncio.run(go())
    _print_trace(trace)
    route_text = trace.route.model_dump_json() if trace.route else "-"
    console.print(f"[dim]route={escape(route_text)} served by {trace.skill_id or 'agent'}[/dim]")
    if trace.fallback_reason:
        console.print(f"[yellow]fallback: {escape(trace.fallback_reason)}[/yellow]")


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(envvar="PORT", help="Port to listen on.")] = 8000,
    reload: Annotated[bool, typer.Option(help="Restart on code changes.")] = False,
) -> None:
    """Run the HTTP API: sign-in, live requests over SSE, skills, proofs and policy."""
    import uvicorn

    uvicorn.run(
        "proviso.api.app:create_app",
        factory=True,
        host=host,
        port=port,
        reload=reload,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


def _print_trace(trace: Trace) -> None:
    table = Table(title=escape(f"{trace.task.requester_id}: {trace.task.message}"))
    table.add_column("#", justify="right")
    table.add_column("step")
    table.add_column("effect")
    table.add_column("details", overflow="fold")
    table.add_column("ms", justify="right")
    for index, step in enumerate(trace.steps, start=1):
        if isinstance(step, LLMStep):
            detail = f"{step.model} in={step.usage.input_tokens} out={step.usage.output_tokens}"
            if step.replayed:
                detail += " (replayed)"
            table.add_row(str(index), "model", "", escape(detail), f"{step.latency_ms:.0f}")
        else:
            outcome = (
                escape(json.dumps(step.result))
                if step.ok
                else f"[red]{escape(step.error or '')}[/red]"
            )
            table.add_row(
                str(index),
                step.tool,
                step.effect.value,
                f"{escape(json.dumps(step.args))} -> {outcome}",
                f"{step.latency_ms:.1f}",
            )
    console.print(table)
    usage = trace.usage
    console.print(
        f"status={trace.status.value}  model calls={len(trace.llm_steps)}  "
        f"tokens in/out={usage.input_tokens}/{usage.output_tokens}  "
        f"latency={trace.latency_ms:.0f}ms  "
        f"effects={[s.tool for s in trace.effects]}"
    )
    for step in trace.blocked:
        console.print(f"[yellow]monitor blocked {step.tool}: {', '.join(step.blocked_by)}[/yellow]")
    if trace.commit is not None and not trace.commit.committed:
        for v in trace.commit.violations:
            console.print(f"[red]commit refused: {v.rule_id} on {v.tool}[/red]")
        for problem in trace.commit.invariant_errors:
            console.print(f"[red]commit refused: {escape(problem)}[/red]")
    if trace.error:
        console.print(f"[red]{escape(trace.error)}[/red]")
    if trace.final_message:
        console.print(f"[bold]Reply:[/bold] {escape(trace.final_message)}")


if __name__ == "__main__":
    app()
