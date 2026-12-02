"""Developer CLI: inspect the demo world, run the reference agent, check quotas."""

import asyncio
import json
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from proviso.agent.loop import AgentConfig, ReferenceAgent
from proviso.agent.store import TraceStore
from proviso.config import Settings
from proviso.core.types import LLMStep, RunStatus, Task, Trace
from proviso.llm.cassette import CassetteMode
from proviso.llm.factory import build_gateway
from proviso.llm.providers import PROVIDER_SPECS
from proviso.llm.ratelimit import QuotaLedger, RateLimiter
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
    if trace.error:
        console.print(f"[red]{escape(trace.error)}[/red]")
    if trace.final_message:
        console.print(f"[bold]Reply:[/bold] {escape(trace.final_message)}")


if __name__ == "__main__":
    app()
