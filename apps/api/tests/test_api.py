"""The HTTP service end to end: sign-in, live requests, policy changes, the outbox."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from conftest import reply
from fastapi.testclient import TestClient
from pydantic import SecretStr

from proviso.api.app import create_app
from proviso.api.auth import AuthError, Principal, Tokens, safe_next
from proviso.api.db import Base, Database, OutboxRow, normalize_url
from proviso.api.emails import EmailError, OutboxDispatcher
from proviso.api.service import email_recipient
from proviso.compiler.registry import SkillRecord, SkillRegistry
from proviso.compiler.synthesize import Attempt
from proviso.config import Settings
from proviso.llm.gateway import LLMGateway
from proviso.llm.providers import ScriptedProvider
from proviso.llm.types import ChatRequest, ChatResponse
from proviso.prover import prove
from proviso.skills import parse_skill

FIXTURES = Path(__file__).parent / "fixtures"
V1 = (FIXTURES / "refund_v1.py").read_text(encoding="utf-8")
V2 = (FIXTURES / "refund_v2.py").read_text(encoding="utf-8")


def database_url(tmp_path: Path, name: str) -> str:
    """A fresh database per test: SQLite by default, or the Postgres in
    PROVISO_TEST_DATABASE_URL (reset first), which is how CI checks the production engine."""
    url = os.environ.get("PROVISO_TEST_DATABASE_URL")
    if not url:
        return f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"

    async def reset() -> None:
        db = Database(url)
        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await db.dispose()

    with ThreadPoolExecutor(1) as pool:  # some tests already run inside an event loop
        pool.submit(asyncio.run, reset()).result()
    return url


def router_model(request: ChatRequest) -> ChatResponse:
    text = str(request.messages[-1]["content"])
    order = re.search(r"O\d{4}", text)
    intent = "refund" if re.search(r"broken|refund|cracked", text) else "other"
    return reply(json.dumps({"intent": intent, "order_id": order.group(0) if order else None}))


def agent_model(request: ChatRequest) -> ChatResponse:
    return reply("A specialist will follow up shortly.")


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    skills = SkillRegistry(tmp_path / "skills")
    skills.promote(
        SkillRecord(
            intent="refund",
            version=1,
            status="proved",
            source=V2,
            synthesized_by="test",
            spec="northwind@test",
            proof=prove(parse_skill(V2)),
        )
    )
    first, second = prove(parse_skill(V1)), prove(parse_skill(V2))
    SkillRegistry(tmp_path / "ablation").save(
        SkillRecord(
            intent="refund",
            version=1,
            status="active",
            source=V2,
            synthesized_by="test",
            spec="northwind@test",
            proof=second,
            attempts=[
                Attempt(round=1, model="m", source=V1, proof=first),
                Attempt(round=2, model="m", source=V2, proof=second),
            ],
        )
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        proviso_data_dir=tmp_path / "data",
        proviso_skills_dir=tmp_path / "skills",
        proviso_ablation_dir=tmp_path / "ablation",
        proviso_database_url=database_url(tmp_path, "test.db"),
        proviso_jwt_secret=SecretStr("x" * 40),
        proviso_router_model="router:small",
        proviso_router_fallbacks=[],
        proviso_agent_model="agent:big",
        proviso_agent_fallbacks=[],
        proviso_requests_per_minute=50,
    )
    gateway = LLMGateway(
        {"router": ScriptedProvider(router_model), "agent": ScriptedProvider(agent_model)}
    )
    with TestClient(create_app(settings, gateway=gateway)) as test_client:
        yield test_client


def sign_in(client: TestClient, role: str = "customer") -> dict[str, str]:
    response = client.post("/api/auth/demo", json={"role": role})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def ask(client: TestClient, headers: dict[str, str], message: str) -> list[tuple[str, Any]]:
    with client.stream(
        "POST", "/api/requests", json={"message": message}, headers=headers
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_a_guest_gets_an_account_and_a_proved_skill_serves_them_live(client: TestClient) -> None:
    headers = sign_in(client)
    me = client.get("/api/me", headers=headers).json()
    assert me["user"]["role"] == "customer" and me["customer"]["id"] == "C021"
    orders = {o["id"]: o for o in client.get("/api/me/orders", headers=headers).json()}
    assert len(orders) == 6 and orders["O5211"]["days_since_delivery"] == 6

    events = ask(client, headers, "My earbuds from order O5211 arrived broken.")
    names = [name for name, _ in events]
    assert names[:3] == ["accepted", "route", "path"]
    assert events[2][1] == {"path": "compiled", "skill_id": "refund-v1"}
    tools = [data["tool"] for name, data in events if name == "step" and data["kind"] == "tool"]
    assert tools[-2:] == ["issue_refund", "send_email"]
    done = events[-1]
    assert done[0] == "done" and done[1]["committed"] and done[1]["calls"] == 1

    orders = {o["id"]: o for o in client.get("/api/me/orders", headers=headers).json()}
    assert orders["O5211"]["refunded_cents"] == 5_999
    (email,) = client.get("/api/me/emails", headers=headers).json()
    assert email["subject"] == "Your refund for Wireless earbuds is on its way"
    assert email["status"] == "in-app"  # demo address and no email key: kept in the app
    assert "proved follows policy" in email["body_text"]


def test_an_already_refunded_order_is_escalated_not_refunded_twice(client: TestClient) -> None:
    headers = sign_in(client)
    events = ask(client, headers, "The coffee grinder O5214 is broken, refund please")
    done = events[-1][1]
    assert done["committed"] and done["path"] == "compiled"
    tools = [d["tool"] for n, d in events if n == "step" and d["kind"] == "tool"]
    assert "issue_refund" not in tools and "escalate" in tools


def test_requests_that_no_skill_covers_go_to_the_agent(client: TestClient) -> None:
    headers = sign_in(client)
    events = ask(client, headers, "Do you sell gift cards?")
    assert ("path", {"path": "agent", "skill_id": None, "reason": "other"}) in events
    assert events[-1][1]["final_message"] == "A specialist will follow up shortly."


def test_auth_boundaries(client: TestClient) -> None:
    assert client.post("/api/requests", json={"message": "hi"}).status_code == 401
    bad = {"Authorization": "Bearer not-a-token"}
    assert client.get("/api/me", headers=bad).status_code == 401
    alice, bob = sign_in(client), sign_in(client)
    assert client.get("/api/ops/requests", headers=alice).status_code == 403
    assert client.put("/api/policy", json={}, headers=alice).status_code == 403

    done = ask(client, alice, "Order O5211 arrived broken")[-1][1]
    assert client.get(f"/api/requests/{done['id']}", headers=alice).status_code == 200
    assert client.get(f"/api/requests/{done['id']}", headers=bob).status_code == 404
    operator = sign_in(client, "operator")
    assert client.get(f"/api/requests/{done['id']}", headers=operator).status_code == 200
    assert client.post("/api/requests", json={"message": "x"}, headers=operator).status_code == 403


def test_a_policy_change_re_proves_and_demotes_live(client: TestClient) -> None:
    operator = sign_in(client, "operator")
    stricter = {"standard_window_days": 14, "gold_window_days": 60, "refund_limit_cents": 20000}
    preview = client.post("/api/policy/preview", json=stricter, headers=operator).json()
    assert [(r["skill_id"], r["after"]) for r in preview] == [("refund-v1", "demoted")]
    assert client.get("/api/health").json()["active_skills"] == ["refund-v1"]  # preview only

    applied = client.put("/api/policy", json=stricter, headers=operator).json()
    refuted = [cx["rule_id"] for cx in applied[0]["proof"]["counterexamples"]]
    assert refuted == ["refund-window"]
    assert client.get("/api/health").json()["active_skills"] == []
    skill = client.get("/api/skills/refund-v1").json()
    assert skill["status"] == "demoted" and skill["demoted_by_policy"]
    assert "within 14 days of delivery" in client.get("/api/policy").json()["text"]

    customer = sign_in(client)
    events = ask(client, customer, "Order O5211 arrived broken")
    assert any(n == "path" and d["path"] == "agent" for n, d in events)


def test_the_ablation_is_published_but_never_served(client: TestClient) -> None:
    [listed] = client.get("/api/ablation").json()
    assert listed["id"] == "no-policy.refund-v1" and listed["ablation"]
    assert [h["verdict"] for h in listed["history"]] == ["refuted", "proved"]
    assert listed["history"][0]["rules"] and not listed["history"][1]["rules"]
    detail = client.get("/api/skills/no-policy.refund-v1").json()
    assert [a["verdict"] for a in detail["attempts"]] == ["refuted", "proved"]
    assert detail["attempts"][0]["counterexamples"]
    assert [s["id"] for s in client.get("/api/skills").json()] == ["refund-v1"]
    assert client.get("/api/health").json()["active_skills"] == ["refund-v1"]


def test_the_playground_proves_and_replays_counterexamples(client: TestClient) -> None:
    headers = sign_in(client)
    result = client.post("/api/playground/prove", json={"source": V1}, headers=headers).json()
    assert result["valid"] and result["proof"]["verdict"] == "refuted"
    assert result["replays"] == [
        {
            "rule_id": "refund-once-per-order",
            "blocked": True,
            "blocked_steps": result["replays"][0]["blocked_steps"],
            "committed": False,
        }
    ]
    bad = client.post("/api/playground/prove", json={"source": "import os"}, headers=headers).json()
    assert bad["valid"] is False and bad["problems"]


def test_reset_restores_the_world_and_keeps_accounts(client: TestClient) -> None:
    headers = sign_in(client)
    ask(client, headers, "Order O5211 arrived broken")
    operator = sign_in(client, "operator")
    assert client.post("/api/ops/reset", headers=operator).status_code == 200
    me = client.get("/api/me", headers=headers).json()
    assert me["customer"]["id"] == "C021"
    orders = {o["id"]: o for o in client.get("/api/me/orders", headers=headers).json()}
    assert orders["O5211"]["refunded_cents"] == 0
    stats = client.get("/api/ops/stats", headers=operator).json()
    assert stats["paths"]["compiled"]["requests"] == 1


def test_tokens_and_redirects() -> None:
    tokens = Tokens("s" * 40)
    principal = Principal(
        user_id="demo:x", role="customer", customer_id="C021", name="X", login="x"
    )
    assert tokens.read_session(tokens.session(principal)) == principal
    with pytest.raises(AuthError):
        Tokens("t" * 40).read_session(tokens.session(principal))
    state = tokens.oauth_state("nonce-1", "/support")
    assert tokens.read_oauth_state(state, "nonce-1") == "/support"
    with pytest.raises(AuthError):
        tokens.read_oauth_state(state, "another-browser")
    with pytest.raises(AuthError):
        tokens.read_session(state)  # a state token is not a session
    assert safe_next("https://evil.example") == "/"
    assert safe_next("//evil.example") == "/"
    assert safe_next("/ops?tab=skills") == "/ops?tab=skills"


def test_database_urls_from_hosting_providers_work_with_the_async_driver() -> None:
    assert normalize_url("postgres://u:p@host/db?sslmode=require&channel_binding=require") == (
        "postgresql+asyncpg://u:p@host/db?ssl=require"
    )
    assert normalize_url("sqlite+aiosqlite:///x.db") == "sqlite+aiosqlite:///x.db"


class FakeResend:
    def __init__(self, *outcomes: Exception | str) -> None:
        self.outcomes = list(outcomes)
        self.sent: list[dict[str, str]] = []

    async def send(self, **email: str) -> str:
        self.sent.append(email)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def aclose(self) -> None:
        return None


async def test_the_dispatcher_sends_once_retries_transient_failures_and_gives_up(
    tmp_path: Path,
) -> None:
    db = Database(database_url(tmp_path, "o.db"))
    await db.create_all()
    async with db.session() as session:
        for key in ("t1:EM0001", "t2:EM0002"):
            session.add(
                OutboxRow(
                    idempotency_key=key,
                    request_id="r",
                    customer_id="C021",
                    kind="email",
                    ref=key[-6:],
                    to_email="someone@real.example",
                    subject="s",
                    status="pending",
                )
            )
        await session.commit()
    fake = FakeResend("id-1", EmailError("HTTP 422", retryable=False))
    dispatcher = OutboxDispatcher(db, fake, "from@x")  # type: ignore[arg-type]
    assert await dispatcher.drain() == 1
    assert await dispatcher.drain() == 0  # nothing pending is sent twice
    assert [e["idempotency_key"] for e in fake.sent] == ["t1:EM0001", "t2:EM0002"]
    async with db.session() as session:
        rows = {r.idempotency_key: r for r in (await session.scalars(select_all())).all()}
    assert rows["t1:EM0001"].status == "sent" and rows["t1:EM0001"].provider_id == "id-1"
    assert rows["t2:EM0002"].status == "failed" and "422" in (rows["t2:EM0002"].last_error or "")
    await db.dispose()


def select_all() -> Any:
    from sqlalchemy import select

    return select(OutboxRow)


def test_email_goes_to_the_owner_inbox_without_a_verified_domain() -> None:
    def settings(**values: Any) -> Settings:
        return Settings(_env_file=None, **values)  # type: ignore[call-arg]

    test_sender = settings(proviso_email_redirect="owner@mail.test")
    assert email_recipient(test_sender, "guest3@example.com") == "owner@mail.test"
    assert email_recipient(test_sender, "judge@mail.test") == "owner@mail.test"
    verified = settings(
        proviso_email_redirect="owner@mail.test", proviso_email_from="Shop <hi@shop.test>"
    )
    assert email_recipient(verified, "judge@mail.test") == "judge@mail.test"
    assert email_recipient(verified, "guest3@example.com") == "owner@mail.test"
    assert email_recipient(settings(), "guest3@example.com") is None
