"""Developer CLI: inspect the world, run and record the agent, score runs, run skills."""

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
from proviso.config import Settings
from proviso.core.types import LLMStep, RunStatus, Task, Trace, Violation
from proviso.llm.cassette import CassetteMode
from proviso.llm.factory import build_gateway
from proviso.llm.providers import PROVIDER_SPECS
from proviso.llm.ratelimit import QuotaLedger, RateLimiter
from proviso.skills import SkillRejected, parse_skill, run_skill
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
    try:
        program = parse_skill(path.read_text(encoding="utf-8"))
    except SkillRejected as exc:
        console.print("[red]Skill rejected:[/red]")
        for problem in exc.problems:
            console.print(f"  - {escape(problem)}")
        raise typer.Exit(code=1) from None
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
