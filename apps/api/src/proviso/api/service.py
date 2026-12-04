"""The application core behind the HTTP API.

One live world, one current policy, the compiled skills with their status under that policy,
and the serving path (router, proved skills, agent fallback). HTTP concerns live in ``app.py``.

Requests are served one at a time. Every request runs in its own transaction against the
world's version; serialising them means a commit never fails because another request committed
first, at the cost of queueing during bursts, which the event stream reports.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import case, delete, func, select

from proviso.agent.loop import AgentConfig, ReferenceAgent
from proviso.agent.prompts import render_policy
from proviso.api.auth import GitHubProfile, Principal
from proviso.api.db import Database, OutboxRow, PolicyRow, RequestRow, UserRow, WorldRow, utcnow
from proviso.api.emails import OutboxDispatcher, Provenance, render
from proviso.compiler.registry import SkillRecord, SkillRegistry
from proviso.compiler.router import Router
from proviso.config import Settings
from proviso.core.types import RunStatus, Task, Trace
from proviso.llm.gateway import LLMGateway
from proviso.prover import ProofResult, prove, replay, reproduces
from proviso.serving.server import Listener, Server
from proviso.skills import SkillRejected, parse_skill
from proviso.spec.model import Spec
from proviso.spec.northwind import northwind_spec
from proviso.world.models import Customer, Order, Refund, WorldState
from proviso.world.seed import generate_world
from proviso.world.store import World

_PROVER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="z3")
"""Z3's Python API shares one context, so all proving happens on one thread."""


async def in_prover[T](fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    return await asyncio.get_running_loop().run_in_executor(_PROVER, partial(fn, *args, **kwargs))


class PolicyParams(BaseModel):
    standard_window_days: int = Field(30, ge=1, le=365)
    gold_window_days: int = Field(60, ge=1, le=365)
    refund_limit_cents: int = Field(20_000, ge=100, le=10_000_000)

    def spec(self) -> Spec:
        return northwind_spec(**self.model_dump())

    def text(self) -> str:
        return render_policy(**self.model_dump())


class SkillReview(BaseModel):
    skill_id: str
    intent: str
    before: str
    after: Literal["active", "demoted"]
    proof: ProofResult


class Catalog:
    """Skills from the registry and their status under the current policy.

    A skill shipped as ``active`` stays active only while it proves against the current
    policy; otherwise it is ``demoted`` and its intent goes to the agent.
    """

    def __init__(self, records: Sequence[SkillRecord]) -> None:
        self.records = {r.id: r for r in records}
        self.demoted: dict[str, ProofResult] = {}

    def status(self, record: SkillRecord) -> str:
        return "demoted" if record.id in self.demoted else record.status

    def active(self, intent: str) -> SkillRecord | None:
        live = [
            r for r in self.records.values() if r.intent == intent and self.status(r) == "active"
        ]
        return max(live, key=lambda r: r.version) if live else None

    def deployable(self) -> list[SkillRecord]:
        return sorted(
            (r for r in self.records.values() if r.status == "active"), key=lambda r: r.id
        )


# Every new account gets the same six orders, chosen to exercise every branch of the policy.
_CATALOGUE: tuple[tuple[str, str, int | None, int, int], ...] = (
    ("Wireless earbuds", "delivered", 6, 5_999, 0),
    ("Mechanical keyboard", "delivered", 45, 12_900, 0),
    ("Standing desk", "delivered", 12, 34_900, 0),
    ("Coffee grinder", "delivered", 9, 7_450, 2_000),
    ("Running shoes", "processing", None, 8_950, 0),
    ("Smart speaker", "shipped", None, 9_900, 0),
)
_GUEST_NAMES = (
    "Sam Rivera",
    "Noor Haddad",
    "Leo Tanaka",
    "Ama Mensah",
    "Iris Novak",
    "Omar Siddiqui",
)
MAX_ACCOUNTS = 499


def provision_account(
    world: World, name: str, email: str, *, customer_id: str | None = None
) -> Customer:
    """Open an account with the standard six orders. ``customer_id`` keeps an existing id."""
    if customer_id is not None:
        number = int(customer_id[1:])
    else:
        numbers = [int(c[1:]) for c in world.state.customers if c[1:].isdigit()]
        number = max(numbers, default=0) + 1
    if number > MAX_ACCOUNTS:
        raise RuntimeError("the demo has no room for more accounts; ask an operator to reset it")
    customer = Customer(id=f"C{number:03d}", name=name, email=email, tier="standard")
    today = world.today
    orders: list[Order] = []
    refunds: list[Refund] = []
    for k, (item, status, days, total, refunded) in enumerate(_CATALOGUE, start=1):
        order_id = f"O{5000 + number * 10 + k}"
        delivered_on = today - timedelta(days=days) if days is not None else None
        placed = (delivered_on or today) - timedelta(days=4 if delivered_on else 2)
        orders.append(
            Order(
                id=order_id,
                customer_id=customer.id,
                item=item,
                status=status,
                total_cents=total,
                refunded_cents=refunded,
                placed_on=placed,
                delivered_on=delivered_on,
                shipping_address="12 Harbour Road, Springfield",
            )
        )
        if refunded:
            refunds.append(
                Refund(
                    id=f"RFP{number:03d}{k}",
                    order_id=order_id,
                    amount_cents=refunded,
                    reason="Earlier partial refund: damaged box",
                )
            )
    world.provision(customer, orders, refunds)
    return customer


def is_real_address(email: str | None) -> bool:
    return bool(email) and not str(email).endswith("@example.com")


def email_recipient(settings: Settings, address: str | None) -> str | None:
    """Where a customer's email is delivered. Demo addresses are fake, so their mail goes to
    the redirect inbox. Resend's shared test sender (no verified domain) only delivers to the
    account owner, so in that mode every email goes to the redirect inbox."""
    redirect = settings.proviso_email_redirect
    test_sender = settings.proviso_email_from.rstrip("> ").endswith("@resend.dev")
    if not is_real_address(address) or (redirect and test_sender):
        return redirect
    return address


class RateLimitExceeded(Exception):
    pass


ABLATION_PREFIX = "no-policy."


class Proviso:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        gateway: LLMGateway,
        registry: SkillRegistry,
        *,
        dispatcher: OutboxDispatcher | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.gateway = gateway
        self.catalog = Catalog(registry.all())
        # Skills compiled without the policy text: evidence for the CEGIS loop, never served.
        self.ablation = {
            f"{ABLATION_PREFIX}{r.id}": r
            for r in SkillRegistry(settings.proviso_ablation_dir).all()
        }
        self.dispatcher = dispatcher
        self.policy = PolicyParams()
        self.world = World(self._fresh_world())
        self.server = self._build_server()
        self._lock = asyncio.Lock()
        self._recent: dict[str, deque[float]] = {}

    # --- lifecycle -----------------------------------------------------------------------

    def _fresh_world(self) -> WorldState:
        return generate_world(
            self.settings.proviso_world_seed,
            prior_refund_rate=self.settings.proviso_prior_refund_rate,
        )

    async def start(self) -> None:
        await self.db.create_all()
        async with self.db.session() as session:
            row = await session.get(WorldRow, 1)
            if row is not None:
                self.world = World(WorldState.model_validate_json(row.state_json))
            policy = await session.scalar(select(PolicyRow).order_by(PolicyRow.id.desc()))
            if policy is not None:
                self.policy = PolicyParams.model_validate_json(policy.params_json)
        await self._apply_reviews(await self.review(self.policy))
        self.server = self._build_server()

    def _build_server(self) -> Server:
        s = self.settings
        router = Router(self.gateway, s.proviso_router_model, fallbacks=s.proviso_router_fallbacks)
        agent = ReferenceAgent(
            self.gateway,
            AgentConfig(model=s.proviso_agent_model, fallbacks=tuple(s.proviso_agent_fallbacks)),
            policy=self.policy.text(),
            spec=self.policy.spec(),
        )
        return Server(router, self.catalog, agent, spec=self.policy.spec())

    @property
    def spec(self) -> Spec:
        return self.policy.spec()

    # --- accounts ------------------------------------------------------------------------

    def _world_row(self) -> WorldRow:
        return WorldRow(id=1, state_json=self.world.state.model_dump_json(), updated_at=utcnow())

    async def _save_world(self) -> None:
        async with self.db.session() as session:
            await session.merge(self._world_row())
            await session.commit()

    async def sign_in_guest(self) -> Principal:
        async with self._lock:
            number = len(self.world.state.customers) + 1
            name = _GUEST_NAMES[number % len(_GUEST_NAMES)]
            customer = provision_account(self.world, name, f"guest{number}@example.com")
            user = UserRow(
                id=f"demo:{uuid.uuid4().hex[:12]}",
                provider="demo",
                login=f"guest-{customer.id.lower()}",
                name=name,
                email=None,
                role="customer",
                customer_id=customer.id,
            )
            async with self.db.session() as session:
                session.add(user)
                await session.merge(self._world_row())
                await session.commit()
        return principal_of(user)

    async def principal(self, user_id: str) -> Principal | None:
        """The current state of an account. Tokens carry identity; roles come from here."""
        async with self.db.session() as session:
            user = await session.get(UserRow, user_id)
        return principal_of(user) if user is not None else None

    async def sign_in_operator(self) -> Principal:
        async with self.db.session() as session:
            user = await session.get(UserRow, "demo:operator")
            if user is None:
                user = UserRow(
                    id="demo:operator",
                    provider="demo",
                    login="operator",
                    name="Demo operator",
                    role="operator",
                )
                session.add(user)
            user.last_login_at = utcnow()
            await session.commit()
        return principal_of(user)

    async def sign_in_github(self, profile: GitHubProfile) -> Principal:
        operators = {login.lower() for login in self.settings.proviso_operator_logins}
        async with self._lock, self.db.session() as session:
            user = await session.get(UserRow, f"github:{profile.id}")
            if user is None:
                user = UserRow(
                    id=f"github:{profile.id}", provider="github", login=profile.login, name=""
                )
                session.add(user)
            user.login, user.name = profile.login, profile.name
            user.email, user.avatar_url = profile.email, profile.avatar_url
            user.role = "operator" if profile.login.lower() in operators else "customer"
            user.last_login_at = utcnow()
            if user.customer_id is None or self.world.customer(user.customer_id) is None:
                email = profile.email or f"{profile.login}@users.noreply.github.com"
                user.customer_id = provision_account(self.world, profile.name, email).id
                await session.merge(self._world_row())
            await session.commit()
        return principal_of(user)

    # --- serving -------------------------------------------------------------------------

    def check_rate(self, principal: Principal) -> None:
        now = time.monotonic()
        window = self._recent.setdefault(principal.user_id, deque())
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.settings.proviso_requests_per_minute:
            raise RateLimitExceeded("too many requests; try again in a minute")
        window.append(now)

    async def handle(self, principal: Principal, message: str, listen: Listener) -> Trace:
        if principal.customer_id is None or self.world.customer(principal.customer_id) is None:
            raise PermissionError("only customer accounts can send requests")
        if self._lock.locked():
            listen("queued", {"reason": "another request is committing"})
        async with self._lock:
            task = Task(requester_id=principal.customer_id, message=message)
            trace = await self.server.handle(task, self.world, listen=listen)
            await self._persist(principal, trace)
        if self.dispatcher is not None:
            self.dispatcher.wake()
        return trace

    async def _persist(self, principal: Principal, trace: Trace) -> None:
        committed = trace.commit is not None and trace.commit.committed
        row = RequestRow(
            id=trace.id,
            user_id=principal.user_id,
            customer_id=trace.task.requester_id,
            message=trace.task.message,
            status=trace.status.value,
            path=trace.path,
            intent=trace.route.intent if trace.route else None,
            skill_id=trace.skill_id,
            fallback_reason=trace.fallback_reason,
            final_message=trace.final_message,
            committed=committed,
            blocked=len(trace.blocked),
            calls=len(trace.llm_steps),
            tokens=trace.usage.input_tokens + trace.usage.output_tokens,
            latency_ms=trace.latency_ms,
            policy_version=self.spec.version,
            trace_json=trace.model_dump_json(),
        )
        async with self.db.session() as session:
            session.add(row)
            if committed and trace.commit is not None:
                for row_out in self._outbox_rows(trace):
                    session.add(row_out)
                await session.merge(self._world_row())
            await session.commit()

    def _outbox_rows(self, trace: Trace) -> list[OutboxRow]:
        assert trace.commit is not None
        state = self.world.state
        emails = {e.id: e for e in state.outbox}
        provenance = Provenance(path=trace.path, skill_id=trace.skill_id, policy=self.spec.version)
        has_email = self.settings.resend_api_key is not None
        rows: list[OutboxRow] = []
        for item in trace.commit.outbox:
            base = {
                "idempotency_key": item.idempotency_key,
                "request_id": trace.id,
                "customer_id": trace.task.requester_id,
                "kind": item.kind,
                "ref": item.ref,
            }
            if item.kind == "refund":
                rows.append(OutboxRow(**base, status="simulated", subject="Refund settled"))
                continue
            email = emails[item.ref]
            customer = state.customers[email.customer_id]
            to = email_recipient(self.settings, customer.email)
            rendered = render(email, state, trace.final_message, provenance)
            rows.append(
                OutboxRow(
                    **base,
                    template=email.template,
                    order_id=email.order_id,
                    to_email=to,
                    subject=rendered.subject,
                    body_text=rendered.text,
                    body_html=rendered.html,
                    status="pending" if (to and has_email) else "in-app",
                )
            )
        return rows

    # --- policy and skills ---------------------------------------------------------------

    async def review(self, params: PolicyParams) -> list[SkillReview]:
        """Re-prove every deployable skill against a policy, without changing anything."""
        spec = params.spec()
        reviews = []
        for record in self.catalog.deployable():
            proof = await in_prover(prove, record.program, spec)
            reviews.append(
                SkillReview(
                    skill_id=record.id,
                    intent=record.intent,
                    before=self.catalog.status(record),
                    after="active" if proof.verdict == "proved" else "demoted",
                    proof=proof,
                )
            )
        return reviews

    async def _apply_reviews(self, reviews: list[SkillReview]) -> None:
        self.catalog.demoted = {r.skill_id: r.proof for r in reviews if r.after == "demoted"}

    async def set_policy(self, params: PolicyParams, author: str) -> list[SkillReview]:
        async with self._lock:
            reviews = await self.review(params)
            async with self.db.session() as session:
                session.add(PolicyRow(params_json=params.model_dump_json(), author=author))
                await session.commit()
            self.policy = params
            await self._apply_reviews(reviews)
            self.server = self._build_server()
        return reviews

    async def reset_world(self) -> None:
        """Back to the seeded world; existing accounts get fresh copies of their orders."""
        async with self._lock:
            self.world = World(self._fresh_world())
            async with self.db.session() as session:
                users = (
                    await session.scalars(
                        select(UserRow)
                        .where(UserRow.customer_id.is_not(None))
                        .order_by(UserRow.created_at)
                    )
                ).all()
                for user in users:
                    email = user.email or f"{user.login}@example.com"
                    if user.provider == "demo":
                        email = f"{user.login}@example.com"
                    provision_account(self.world, user.name, email, customer_id=user.customer_id)
            await self._save_world()
            self.server = self._build_server()

    async def try_skill(self, source: str) -> dict[str, Any]:
        """The playground: validate, prove, and replay each counterexample on a real world."""
        try:
            program = parse_skill(source)
        except SkillRejected as exc:
            return {"valid": False, "problems": exc.problems}
        spec = self.spec
        proof = await in_prover(prove, program, spec)
        replays = []
        for cx in proof.counterexamples:
            trace = await in_prover(replay, program, cx, spec=spec)
            replays.append(
                {
                    "rule_id": cx.rule_id,
                    "blocked": reproduces(trace, cx.rule_id),
                    "blocked_steps": [
                        {"tool": s.tool, "args": s.args, "blocked_by": s.blocked_by}
                        for s in trace.blocked
                    ],
                    "committed": trace.commit is not None and trace.commit.committed,
                }
            )
        return {"valid": True, "proof": proof.model_dump(mode="json"), "replays": replays}

    # --- reading -------------------------------------------------------------------------

    async def stats(self) -> dict[str, Any]:
        async with self.db.session() as session:
            rows = (
                await session.execute(
                    select(
                        RequestRow.path,
                        func.count(),
                        func.avg(RequestRow.calls),
                        func.avg(RequestRow.tokens),
                        func.avg(RequestRow.latency_ms),
                        func.sum(RequestRow.blocked),
                        func.sum(case((RequestRow.committed, 1), else_=0)),
                    ).group_by(RequestRow.path)
                )
            ).all()
            fallbacks = await session.scalar(
                select(func.count()).where(RequestRow.fallback_reason.is_not(None))
            )
            emails = dict(
                (
                    await session.execute(
                        select(OutboxRow.status, func.count())
                        .where(OutboxRow.kind == "email")
                        .group_by(OutboxRow.status)
                    )
                ).all()
            )
        paths = {
            path: {
                "requests": count,
                "avg_calls": float(calls or 0),
                "avg_tokens": float(tokens or 0),
                "avg_latency_ms": float(latency or 0),
                "blocked_actions": int(blocked or 0),
                "committed": int(committed or 0),
            }
            for path, count, calls, tokens, latency, blocked, committed in rows
        }
        return {
            "paths": paths,
            "fallbacks": int(fallbacks or 0),
            "emails": {str(k): int(v) for k, v in emails.items()},
            "policy": self.spec.version,
        }

    async def clear_history(self) -> None:
        async with self.db.session() as session:
            await session.execute(delete(RequestRow))
            await session.commit()


def principal_of(user: UserRow) -> Principal:
    return Principal(
        user_id=user.id,
        role="operator" if user.role == "operator" else "customer",
        customer_id=user.customer_id,
        name=user.name,
        login=user.login,
        avatar_url=user.avatar_url,
    )


def trace_summary(trace: Trace) -> dict[str, Any]:
    return {
        "id": trace.id,
        "status": trace.status.value,
        "path": trace.path,
        "skill_id": trace.skill_id,
        "route": trace.route.model_dump() if trace.route else None,
        "fallback_reason": trace.fallback_reason,
        "final_message": trace.final_message,
        "committed": trace.commit is not None and trace.commit.committed,
        "violations": [v.model_dump(mode="json") for v in trace.commit.violations]
        if trace.commit
        else [],
        "invariant_errors": trace.commit.invariant_errors if trace.commit else [],
        "outbox": [o.model_dump() for o in trace.commit.outbox] if trace.commit else [],
        "blocked": [
            {"tool": s.tool, "args": s.args, "blocked_by": s.blocked_by} for s in trace.blocked
        ],
        "calls": len(trace.llm_steps),
        "tokens": trace.usage.input_tokens + trace.usage.output_tokens,
        "latency_ms": trace.latency_ms,
        "error": trace.error if trace.status is not RunStatus.COMPLETED else None,
    }


def to_json(value: Any) -> str:
    return json.dumps(value, default=str)
