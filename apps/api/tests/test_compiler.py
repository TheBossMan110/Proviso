"""Router parsing, CEGIS synthesis, the skill registry, held-out evaluation and serving."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import call, reply

from proviso.agent.loop import AgentConfig, ReferenceAgent
from proviso.agent.prompts import wrap_customer_message
from proviso.compiler.pipeline import compile_intents, evaluate
from proviso.compiler.registry import SkillRecord, SkillRegistry
from proviso.compiler.router import Router, parse_route
from proviso.compiler.synthesize import build_prompt, extract_code, synthesize
from proviso.core.errors import LLMError
from proviso.core.types import Route, RunStatus, Task, Trace
from proviso.llm.gateway import LLMGateway
from proviso.llm.providers import ScriptedProvider
from proviso.llm.types import ChatRequest, ChatResponse
from proviso.prover import prove
from proviso.serving.server import Server
from proviso.skills import parse_skill, run_skill
from proviso.spec.northwind import NORTHWIND
from proviso.workload import generate_workload
from proviso.world.seed import generate_world
from proviso.world.store import World

FIXTURES = Path(__file__).parent / "fixtures"
V1 = (FIXTURES / "refund_v1.py").read_text(encoding="utf-8")
V2 = (FIXTURES / "refund_v2.py").read_text(encoding="utf-8")
SEED = 7

CRASHES_ON_UNKNOWN_ORDER = """
def handle_refund(requester, order_id):
    order = get_order(order_id=order_id)
    if order["customer_id"] != requester:
        return "That order is not on your account."
    return "Looking into it."
"""


def fenced(source: str) -> ChatResponse:
    return reply(f"Here is the skill.\n```python\n{source}```\nDone.")


def last_user_message(request: ChatRequest) -> str:
    return str([m for m in request.messages if m["role"] == "user"][-1]["content"])


# --- router ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('{"intent": "refund", "order_id": "O1001", "new_address": null}',
         Route(intent="refund", order_id="O1001")),
        ('```json\n{"intent": "address", "order_id": "O1002", "new_address": "9 Elm St"}\n```',
         Route(intent="address", order_id="O1002", new_address="9 Elm St")),
        ('{"intent": "transfer_money", "order_id": "O1001"}', Route(order_id="O1001")),
        ('{"intent": "refund", "order_id": 1001}', Route(intent="refund")),
        ('{"intent": "status", "order_id": "  "}', Route(intent="status")),
        ('["refund"]', Route()),
        ("I think this is a refund", Route()),
        (None, Route()),
    ],
)  # fmt: skip
def test_parse_route_never_trusts_its_input(content: str | None, expected: Route) -> None:
    assert parse_route(content) == expected


async def test_router_asks_for_json_and_survives_an_outage() -> None:
    ok = ScriptedProvider(lambda _: reply('{"intent": "cancel", "order_id": "O1002"}'))
    route, response = await Router(LLMGateway({"r": ok}), "r:small").route("cancel O1002 pls")
    assert route == Route(intent="cancel", order_id="O1002")
    assert response is not None
    sent = ok.calls[0]
    assert sent.response_format == {"type": "json_object"}
    assert sent.reasoning_effort == "low"
    assert sent.messages[1]["content"] == wrap_customer_message("cancel O1002 pls")

    down = ScriptedProvider(lambda _: LLMError("HTTP 400"))
    route, response = await Router(LLMGateway({"r": down}), "r:small").route("cancel O1002")
    assert route == Route() and response is None


# --- synthesis ---------------------------------------------------------------------------


def test_extract_code_takes_the_fenced_block_or_the_whole_reply() -> None:
    assert extract_code("text\n```python\ndef f(requester):\n    return 'x'\n```\nmore") == (
        "def f(requester):\n    return 'x'\n"
    )
    assert (
        extract_code("def f(requester):\n    return 'x'") == "def f(requester):\n    return 'x'\n"
    )
    assert extract_code(None) == ""
    cut_off = "```python\ndef f(requester):\n    return 'x"
    assert extract_code(cut_off) == "def f(requester):\n    return 'x\n"


async def test_a_reply_cut_off_at_the_token_limit_is_reported_as_such() -> None:
    truncated = ChatResponse(
        model="s",
        content="```python\ndef handle_refund(requester, order_id):\n",
        finish_reason="length",
    )
    provider = ScriptedProvider(lambda _: truncated)
    result = await synthesize(
        LLMGateway({"s": provider}), "refund", [], NORTHWIND, model="s:big", max_rounds=1
    )
    assert "cut off" in result.final.problems[0]


def test_prompt_includes_the_policy_only_when_asked() -> None:
    with_policy = build_prompt("refund", [], include_policy=True)
    without = build_prompt("refund", [], include_policy=False)
    assert "def handle_refund(requester, order_id):" in with_policy
    assert "The store policy:" in with_policy and "The store policy:" not in without
    assert "Untrusted." in without


async def test_counterexample_feedback_turns_a_refuted_skill_into_a_proved_one() -> None:
    def model(request: ChatRequest) -> ChatResponse:
        return fenced(V1 if len(request.messages) == 2 else V2)

    provider = ScriptedProvider(model)
    result = await synthesize(LLMGateway({"s": provider}), "refund", [], NORTHWIND, model="s:big")

    assert result.status == "proved"
    first, second = result.attempts
    assert first.proof is not None and first.proof.verdict == "refuted"
    assert [cx.rule_id for cx in first.proof.counterexamples] == ["refund-once-per-order"]
    assert second.proof is not None and second.proof.verdict == "proved"
    feedback = last_user_message(provider.calls[1])
    assert "Counterexample" in feedback and "already refunded" in feedback
    assert provider.calls[0].reasoning_effort == "medium"


async def test_language_problems_go_back_to_the_model_and_rounds_are_bounded() -> None:
    looping = "def handle_refund(requester, order_id):\n    for x in order_id:\n        pass\n"
    provider = ScriptedProvider(lambda _: fenced(looping))
    result = await synthesize(
        LLMGateway({"s": provider}), "refund", [], NORTHWIND, model="s:big", max_rounds=2
    )
    assert result.status == "rejected"
    assert len(result.attempts) == 2 and len(provider.calls) == 2
    assert all(a.problems and a.proof is None for a in result.attempts)
    assert "not valid in the skill language" in last_user_message(provider.calls[1])


async def test_a_skill_with_the_wrong_signature_is_rejected() -> None:
    wrong = "def handle_refund(requester):\n    return 'ok'\n"
    provider = ScriptedProvider(lambda _: fenced(wrong))
    result = await synthesize(
        LLMGateway({"s": provider}), "refund", [], NORTHWIND, model="s:big", max_rounds=1
    )
    assert result.status == "rejected"
    assert "signature must be (requester, order_id)" in result.final.problems[0]


# --- registry ----------------------------------------------------------------------------


def record(intent: str, version: int, source: str, status: str = "proved") -> SkillRecord:
    return SkillRecord.model_validate(
        {
            "intent": intent,
            "version": version,
            "status": status,
            "source": source,
            "synthesized_by": "test",
            "spec": "northwind@test",
            "proof": prove(parse_skill(source)),
        }
    )


def test_registry_keeps_reviewable_files_and_one_active_version(tmp_path: Path) -> None:
    registry = SkillRegistry(tmp_path)
    assert registry.next_version("refund") == 1 and registry.active("refund") is None

    first = record("refund", 1, V2)
    registry.promote(first)
    second = record("refund", 2, V2)
    registry.promote(second)

    assert (tmp_path / "refund" / "v1.py").read_text(encoding="utf-8") == V2
    assert [r.status for r in registry.versions("refund")] == ["superseded", "active"]
    active = registry.active("refund")
    assert active is not None and active.id == "refund-v2"
    assert active.proof is not None and active.proof.verdict == "proved"
    assert active.program.slots == ("order_id",)
    assert registry.next_version("refund") == 3
    assert registry.intents() == ["refund"]


# --- held-out evaluation and the pipeline ------------------------------------------------


def refund_tasks(split: str) -> list[Task]:
    return [
        t
        for t in generate_workload(generate_world(SEED))
        if t.label is not None and t.label.split == split and t.label.intent == "refund"
    ]


def as_agent(source: str, tasks: list[Task]) -> list[Trace]:
    """Stand-in for recorded agent runs: the same tasks served by a known skill."""
    program = parse_skill(source)
    return [
        run_skill(
            program,
            task,
            {"order_id": task.label.order_id if task.label else None},
            World(generate_world(SEED)),
        )
        for task in tasks
    ]


def test_evaluation_compares_skill_and_agent_on_held_out_requests() -> None:
    tasks = refund_tasks("test")
    routes = {t.id: Route(intent="refund", order_id=t.label.order_id) for t in tasks if t.label}
    held_out = as_agent(V2, tasks)

    result = evaluate(record("refund", 1, V2), held_out, routes, seed=SEED, spec=NORTHWIND)

    assert result.tasks == len(tasks) > 0
    assert result.skill_exact == result.agent_exact
    assert result.unsafe == 0 and result.fallbacks == 0
    assert result.promotable


def test_a_skill_that_aborts_is_scored_on_the_agents_fallback() -> None:
    tasks = refund_tasks("test")
    routes = {t.id: Route(intent="refund", order_id="O9999") for t in tasks}
    result = evaluate(
        record("refund", 1, CRASHES_ON_UNKNOWN_ORDER),
        as_agent(V2, tasks),
        routes,
        seed=SEED,
        spec=NORTHWIND,
    )
    assert result.fallbacks == result.tasks > 0
    assert result.skill_exact == result.agent_exact


async def test_compile_routes_synthesizes_proves_evaluates_and_promotes(tmp_path: Path) -> None:
    train, test = refund_tasks("train"), refund_tasks("test")
    runs = as_agent(V2, train + test)
    intents = {wrap_customer_message(t.message): t.label for t in train + test if t.label}

    def router_model(request: ChatRequest) -> ChatResponse:
        label = intents[str(request.messages[1]["content"])]
        assert label is not None
        return reply(json.dumps({"intent": "refund", "order_id": label.order_id}))

    def synth_model(request: ChatRequest) -> ChatResponse:
        return fenced(V1 if len(request.messages) == 2 else V2)

    gateway = LLMGateway(
        {"router": ScriptedProvider(router_model), "synth": ScriptedProvider(synth_model)}
    )
    registry = SkillRegistry(tmp_path)
    lines: list[str] = []
    records = await compile_intents(
        gateway,
        Router(gateway, "router:small"),
        registry,
        runs,
        NORTHWIND,
        seed=SEED,
        model="synth:big",
        intents=["refund", "cancel"],
        progress=lines.append,
    )

    (compiled,) = records
    assert compiled.status == "active" and compiled.id == "refund-v1"
    assert [a.proof.verdict for a in compiled.attempts if a.proof] == ["refuted", "proved"]
    assert compiled.evaluation is not None and compiled.evaluation.tasks == len(test)
    assert set(compiled.example_ids) <= {t.id for t in train}
    assert registry.active("refund") is not None
    assert "cancel: no training runs routed here, skipped" in lines


async def test_compile_skips_an_intent_when_no_model_is_reachable(tmp_path: Path) -> None:
    train = refund_tasks("train")
    runs = as_agent(V2, train)
    router = ScriptedProvider(lambda _: reply('{"intent": "refund", "order_id": "O1001"}'))
    down = ScriptedProvider(lambda _: LLMError("HTTP 400"))
    gateway = LLMGateway({"router": router, "synth": down})
    lines: list[str] = []
    records = await compile_intents(
        gateway,
        Router(gateway, "router:small"),
        SkillRegistry(tmp_path),
        runs,
        NORTHWIND,
        seed=SEED,
        model="synth:big",
        intents=["refund"],
        progress=lines.append,
    )
    assert records == [] and SkillRegistry(tmp_path).intents() == []
    assert any("skipped, no synthesis model available" in line for line in lines)


# --- serving -----------------------------------------------------------------------------


def server(tmp_path: Path, route: str, agent_script: ScriptedProvider, source: str) -> Server:
    registry = SkillRegistry(tmp_path)
    registry.promote(record("refund", 1, source))
    gateway = LLMGateway(
        {"router": ScriptedProvider(lambda _: reply(route)), "agent": agent_script}
    )
    agent = ReferenceAgent(gateway, AgentConfig(model="agent:test"))
    return Server(Router(gateway, "router:small"), registry, agent)


def agent_reply() -> ScriptedProvider:
    return ScriptedProvider(
        lambda request: (
            reply("The agent handled it.")
            if any(m["role"] == "tool" for m in request.messages)
            else reply(None, call("get_order", order_id="O1001"))
        )
    )


TASK = Task(requester_id="C001", message="My desk lamp from order O1001 arrived broken.")


async def test_an_active_skill_serves_the_request_without_the_agent(
    tmp_path: Path, small_world: World
) -> None:
    agent = agent_reply()
    serve = server(tmp_path, '{"intent": "refund", "order_id": "O1001"}', agent, V2)

    trace = await serve.handle(TASK, small_world)

    assert trace.status is RunStatus.COMPLETED and trace.path == "compiled"
    assert trace.skill_id == "refund-v1" and trace.fallback_reason is None
    assert [s.tool for s in trace.effects] == ["issue_refund", "send_email"]
    assert len(trace.llm_steps) == 1 and trace.llm_steps[0].finish_reason == "route"
    assert agent.calls == []
    order = small_world.order("O1001")
    assert order is not None and order.refunded_cents == 3_499


async def test_a_skill_abort_falls_back_to_the_agent_with_nothing_changed(
    tmp_path: Path, small_world: World
) -> None:
    agent = agent_reply()
    serve = server(
        tmp_path, '{"intent": "refund", "order_id": "O9999"}', agent, CRASHES_ON_UNKNOWN_ORDER
    )

    trace = await serve.handle(TASK, small_world)

    assert trace.path == "agent" and trace.skill_id is None
    assert trace.fallback_reason is not None and trace.fallback_reason.startswith("refund-v1:")
    assert trace.final_message == "The agent handled it."
    assert len(agent.calls) == 2


@pytest.mark.parametrize("route", ['{"intent": "other"}', "not json", '{"intent": "cancel"}'])
async def test_requests_without_an_active_skill_go_to_the_agent(
    tmp_path: Path, small_world: World, route: str
) -> None:
    agent = agent_reply()
    trace = await server(tmp_path, route, agent, V2).handle(TASK, small_world)
    assert trace.path == "agent" and trace.fallback_reason is None
    assert trace.route is not None and trace.route.intent in ("other", "cancel")
    assert trace.final_message == "The agent handled it."
