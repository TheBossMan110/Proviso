"""HTTP API: sign-in, requests streamed live over SSE, skills and proofs, policy, operations.

Run with ``proviso serve`` (or ``uvicorn proviso.api.app:create_app --factory``).
"""

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import select

from proviso.api.auth import AuthError, GitHubOAuth, Principal, Tokens, jwt_secret, safe_next
from proviso.api.db import Database, OutboxRow, RequestRow
from proviso.api.emails import OutboxDispatcher, ResendClient
from proviso.api.service import PolicyParams, Proviso, RateLimitExceeded, trace_summary
from proviso.compiler.registry import SkillRecord, SkillRegistry
from proviso.config import Settings
from proviso.core.types import Trace
from proviso.llm.factory import build_gateway
from proviso.llm.gateway import LLMGateway
from proviso.prover.prove import ProofResult

log = logging.getLogger(__name__)

STATE_COOKIE = "proviso_oauth"
MAX_MESSAGE = 1_000
MAX_SKILL_SOURCE = 8_000


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE)


class DemoSignIn(BaseModel):
    role: Literal["customer", "operator"] = "customer"


class SkillSource(BaseModel):
    source: str = Field(min_length=1, max_length=MAX_SKILL_SOURCE)


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def create_app(settings: Settings | None = None, *, gateway: LLMGateway | None = None) -> FastAPI:
    settings = settings or Settings()
    tokens = Tokens(jwt_secret(settings))
    github = (
        GitHubOAuth(
            settings.github_client_id,
            settings.github_client_secret.get_secret_value(),
            f"{settings.proviso_api_url.rstrip('/')}/api/auth/github/callback",
        )
        if settings.github_client_id and settings.github_client_secret
        else None
    )
    background: set[asyncio.Task[Any]] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.proviso_database_url)
        gw = gateway or build_gateway(settings)
        resend = (
            ResendClient(settings.resend_api_key.get_secret_value())
            if settings.resend_api_key
            else None
        )
        dispatcher = OutboxDispatcher(db, resend, settings.proviso_email_from)
        service = Proviso(
            settings, db, gw, SkillRegistry(settings.proviso_skills_dir), dispatcher=dispatcher
        )
        await service.start()
        app.state.service = service
        sender = asyncio.create_task(dispatcher.run_forever())
        try:
            yield
        finally:
            sender.cancel()
            for task in list(background):
                task.cancel()
            await dispatcher.aclose()
            if gateway is None:
                await gw.aclose()
            await db.dispose()

    app = FastAPI(
        title="Proviso API",
        version="0.1.0",
        lifespan=lifespan,
        description="Verification-first compiler for AI agents: the live demo service.",
    )
    origins = sorted({settings.proviso_web_url.rstrip("/"), *settings.proviso_cors_origins})
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type"],
    )

    bearer = HTTPBearer(auto_error=False)

    def service_of(request: Request) -> Proviso:
        service: Proviso = request.app.state.service
        return service

    Service = Annotated[Proviso, Depends(service_of)]

    async def current(
        service: Service,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Principal:
        if credentials is None:
            raise HTTPException(401, "sign in first")
        try:
            claimed = tokens.read_session(credentials.credentials)
        except AuthError:
            raise HTTPException(401, "your session has expired; sign in again") from None
        principal = await service.principal(claimed.user_id)
        if principal is None:
            raise HTTPException(401, "this account no longer exists; sign in again")
        return principal

    User = Annotated[Principal, Depends(current)]

    async def operator(user: User) -> Principal:
        if user.role != "operator":
            raise HTTPException(403, "operators only")
        return user

    Operator = Annotated[Principal, Depends(operator)]

    def session_response(principal: Principal) -> dict[str, Any]:
        return {"token": tokens.session(principal), "user": principal.model_dump()}

    # --- health and sign-in --------------------------------------------------------------

    @app.get("/api/health")
    async def health(service: Service) -> dict[str, Any]:
        return {
            "ok": True,
            "policy": service.spec.version,
            "world_version": service.world.version,
            "active_skills": sorted(
                r.id for r in service.catalog.records.values()
                if service.catalog.status(r) == "active"
            ),
        }  # fmt: skip

    @app.get("/api/auth/config")
    async def auth_config() -> dict[str, bool]:
        return {"github": github is not None, "demo": settings.proviso_demo_logins}

    @app.post("/api/auth/demo")
    async def demo_sign_in(body: DemoSignIn, service: Service) -> dict[str, Any]:
        if not settings.proviso_demo_logins:
            raise HTTPException(404, "demo sign-in is turned off")
        if body.role == "operator":
            principal = await service.sign_in_operator()
        else:
            principal = await service.sign_in_guest()
        return session_response(principal)

    @app.get("/api/auth/github/login")
    async def github_login(next: str = "/") -> RedirectResponse:
        if github is None:
            raise HTTPException(404, "GitHub sign-in is not configured")
        nonce = secrets.token_urlsafe(24)
        response = RedirectResponse(
            github.authorize_url(tokens.oauth_state(nonce, safe_next(next)))
        )
        response.set_cookie(
            STATE_COOKIE,
            nonce,
            max_age=600,
            httponly=True,
            secure=settings.proviso_api_url.startswith("https"),
            samesite="lax",
            path="/api/auth/github",
        )
        return response

    @app.get("/api/auth/github/callback")
    async def github_callback(
        request: Request, service: Service, code: str = "", state: str = ""
    ) -> RedirectResponse:
        if github is None:
            raise HTTPException(404, "GitHub sign-in is not configured")
        web = settings.proviso_web_url.rstrip("/")
        try:
            next_path = tokens.read_oauth_state(state, request.cookies.get(STATE_COOKIE))
            profile = await github.profile(code)
        except AuthError as exc:
            log.warning("GitHub sign-in failed: %s", exc)
            return RedirectResponse(f"{web}/signin?error=github")
        principal = await service.sign_in_github(profile)
        token = tokens.session(principal)
        response = RedirectResponse(f"{web}/auth/callback#token={token}&next={next_path}")
        response.delete_cookie(STATE_COOKIE, path="/api/auth/github")
        return response

    # --- the signed-in customer ----------------------------------------------------------

    @app.get("/api/me")
    async def me(user: User, service: Service) -> dict[str, Any]:
        customer = service.world.customer(user.customer_id) if user.customer_id else None
        return {
            "user": user.model_dump(),
            "customer": customer.model_dump() if customer else None,
            "today": service.world.today.isoformat(),
        }

    @app.get("/api/me/orders")
    async def my_orders(user: User, service: Service) -> list[dict[str, Any]]:
        if user.customer_id is None:
            return []
        today = service.world.today
        return [
            {
                **order.model_dump(mode="json"),
                "days_since_delivery": (today - order.delivered_on).days
                if order.delivered_on
                else None,
            }
            for order in service.world.state.orders.values()
            if order.customer_id == user.customer_id
        ]

    @app.get("/api/me/emails")
    async def my_emails(user: User, service: Service) -> list[dict[str, Any]]:
        if user.customer_id is None:
            return []
        async with service.db.session() as session:
            rows = (
                await session.scalars(
                    select(OutboxRow)
                    .where(OutboxRow.customer_id == user.customer_id, OutboxRow.kind == "email")
                    .order_by(OutboxRow.id.desc())
                    .limit(50)
                )
            ).all()
        return [outbox_view(row) for row in rows]

    @app.get("/api/me/requests")
    async def my_requests(user: User, service: Service) -> list[dict[str, Any]]:
        async with service.db.session() as session:
            rows = (
                await session.scalars(
                    select(RequestRow)
                    .where(RequestRow.user_id == user.user_id)
                    .order_by(RequestRow.created_at.desc())
                    .limit(50)
                )
            ).all()
        return [request_view(row) for row in rows]

    @app.post("/api/requests")
    async def create_request(body: MessageIn, user: User, service: Service) -> StreamingResponse:
        if user.customer_id is None:
            raise HTTPException(403, "only customer accounts can send requests")
        try:
            service.check_rate(user)
        except RateLimitExceeded as exc:
            raise HTTPException(429, str(exc)) from None
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def listen(event: str, payload: dict[str, Any]) -> None:
            queue.put_nowait((event, payload))

        async def work() -> None:
            try:
                trace = await service.handle(user, body.message, listen)
            except Exception:
                log.exception("request failed")
                queue.put_nowait(("error", {"message": "the request failed; nothing was changed"}))
            else:
                queue.put_nowait(("done", trace_summary(trace)))

        # The request runs to completion even if the browser disconnects: half a request
        # is never left behind, and the result is in the history.
        task = asyncio.create_task(work())
        background.add(task)
        task.add_done_callback(background.discard)

        async def stream() -> AsyncIterator[str]:
            yield sse("accepted", {"customer_id": user.customer_id, "policy": service.spec.version})
            while True:
                try:
                    event, payload = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield sse(event, payload)
                if event in ("done", "error"):
                    return

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/requests/{request_id}")
    async def get_request(request_id: str, user: User, service: Service) -> dict[str, Any]:
        async with service.db.session() as session:
            row = await session.get(RequestRow, request_id)
        if row is None or (user.role != "operator" and row.user_id != user.user_id):
            raise HTTPException(404, "no such request")
        trace = Trace.model_validate_json(row.trace_json)
        return {**request_view(row), **trace_summary(trace), "trace": json.loads(row.trace_json)}

    # --- skills, proofs and the policy (public to read) ----------------------------------

    @app.get("/api/skills")
    async def list_skills(service: Service) -> list[dict[str, Any]]:
        return [
            catalog_view(service, r, detail=False)
            for r in sorted(service.catalog.records.values(), key=lambda r: (r.intent, r.version))
        ]

    @app.get("/api/ablation")
    async def list_ablation(service: Service) -> list[dict[str, Any]]:
        """Skills compiled from the runs alone, without the policy text. Never served."""
        return [
            skill_view(r, detail=False, skill_id=key, status=r.status, ablation=True)
            for key, r in sorted(service.ablation.items())
        ]

    @app.get("/api/skills/{skill_id}")
    async def get_skill(skill_id: str, service: Service) -> dict[str, Any]:
        record = service.catalog.records.get(skill_id)
        if record is not None:
            return catalog_view(service, record, detail=True)
        ablated = service.ablation.get(skill_id)
        if ablated is not None:
            return skill_view(
                ablated, detail=True, skill_id=skill_id, status=ablated.status, ablation=True
            )
        raise HTTPException(404, "no such skill")

    @app.get("/api/bench")
    async def bench() -> dict[str, Any]:
        path = settings.proviso_skills_dir / "bench.json"
        if not path.exists():
            raise HTTPException(404, "no benchmark yet; run `proviso bench`")
        result: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return result

    @app.get("/api/policy")
    async def get_policy(service: Service) -> dict[str, Any]:
        spec = service.spec
        return {
            "params": service.policy.model_dump(),
            "version": spec.version,
            "text": service.policy.text(),
            "rules": [
                {"id": r.id, "title": r.title, "tools": sorted(r.tools), "check": r.check}
                for r in spec.rules
            ],
        }

    @app.post("/api/policy/preview")
    async def preview_policy(
        params: PolicyParams, user: User, service: Service
    ) -> list[dict[str, Any]]:
        return [r.model_dump(mode="json") for r in await service.review(params)]

    @app.put("/api/policy")
    async def put_policy(
        params: PolicyParams, user: Operator, service: Service
    ) -> list[dict[str, Any]]:
        reviews = await service.set_policy(params, author=user.login)
        return [r.model_dump(mode="json") for r in reviews]

    @app.post("/api/playground/prove")
    async def playground(body: SkillSource, user: User, service: Service) -> dict[str, Any]:
        try:
            service.check_rate(user)
        except RateLimitExceeded as exc:
            raise HTTPException(429, str(exc)) from None
        return await service.try_skill(body.source)

    # --- operations ----------------------------------------------------------------------

    @app.get("/api/ops/requests")
    async def ops_requests(
        user: Operator, service: Service, limit: Annotated[int, Query(ge=1, le=200)] = 50
    ) -> list[dict[str, Any]]:
        async with service.db.session() as session:
            rows = (
                await session.scalars(
                    select(RequestRow).order_by(RequestRow.created_at.desc()).limit(limit)
                )
            ).all()
        return [request_view(row) for row in rows]

    @app.get("/api/ops/outbox")
    async def ops_outbox(user: Operator, service: Service) -> list[dict[str, Any]]:
        async with service.db.session() as session:
            rows = (
                await session.scalars(select(OutboxRow).order_by(OutboxRow.id.desc()).limit(100))
            ).all()
        return [outbox_view(row, operator=True) for row in rows]

    @app.get("/api/ops/stats")
    async def ops_stats(user: Operator, service: Service) -> dict[str, Any]:
        return await service.stats()

    @app.post("/api/ops/reset")
    async def ops_reset(user: Operator, service: Service) -> dict[str, Any]:
        await service.reset_world()
        return {"ok": True, "world_version": service.world.version}

    return app


def request_view(row: RequestRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "customer_id": row.customer_id,
        "message": row.message,
        "status": row.status,
        "path": row.path,
        "intent": row.intent,
        "skill_id": row.skill_id,
        "fallback_reason": row.fallback_reason,
        "final_message": row.final_message,
        "committed": row.committed,
        "blocked": row.blocked,
        "calls": row.calls,
        "tokens": row.tokens,
        "latency_ms": row.latency_ms,
        "policy_version": row.policy_version,
        "created_at": row.created_at.isoformat(),
    }


def outbox_view(row: OutboxRow, *, operator: bool = False) -> dict[str, Any]:
    view = {
        "id": row.id,
        "request_id": row.request_id,
        "template": row.template,
        "order_id": row.order_id,
        "subject": row.subject,
        "body_text": row.body_text,
        "body_html": row.body_html,
        "status": row.status,
        "created_at": row.created_at.isoformat(),
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
    }
    if operator:
        view |= {
            "customer_id": row.customer_id,
            "kind": row.kind,
            "idempotency_key": row.idempotency_key,
            "attempts": row.attempts,
            "last_error": row.last_error,
            "delivered_to_real_inbox": row.status == "sent",
        }
    return view


def catalog_view(service: Proviso, record: SkillRecord, *, detail: bool) -> dict[str, Any]:
    return skill_view(
        record,
        detail=detail,
        status=service.catalog.status(record),
        demotion=service.catalog.demoted.get(record.id),
    )


def skill_view(
    record: SkillRecord,
    *,
    detail: bool,
    status: str,
    skill_id: str | None = None,
    demotion: ProofResult | None = None,
    ablation: bool = False,
) -> dict[str, Any]:
    proof = demotion or record.proof
    view: dict[str, Any] = {
        "id": skill_id or record.id,
        "intent": record.intent,
        "version": record.version,
        "status": status,
        "shipped_status": record.status,
        "ablation": ablation,
        "synthesized_by": record.synthesized_by,
        "rounds": len(record.attempts),
        "verdict": proof.verdict if proof else None,
        "paths": proof.paths if proof else None,
        "obligations": proof.obligations if proof else None,
        "evaluation": record.evaluation.model_dump() if record.evaluation else None,
        "history": [
            {
                "verdict": a.proof.verdict if a.proof else "invalid",
                "rules": [cx.rule_id for cx in a.proof.counterexamples] if a.proof else [],
            }
            for a in record.attempts
        ],
        "created_at": record.created_at.isoformat(),
    }
    if detail:
        view |= {
            "source": record.source,
            "proof": proof.model_dump(mode="json") if proof else None,
            "shipped_proof": record.proof.model_dump(mode="json") if record.proof else None,
            "demoted_by_policy": demotion is not None,
            "attempts": [
                {
                    "round": a.round,
                    "model": a.model,
                    "source": a.source,
                    "problems": a.problems,
                    "verdict": a.proof.verdict if a.proof else "invalid",
                    "counterexamples": [
                        cx.model_dump(mode="json") for cx in a.proof.counterexamples
                    ]
                    if a.proof
                    else [],
                    "described": [cx.describe() for cx in a.proof.counterexamples]
                    if a.proof
                    else [],
                }
                for a in record.attempts
            ],
            "example_ids": record.example_ids,
            "notes": record.notes,
            "described": [cx.describe() for cx in proof.counterexamples] if proof else [],
        }
    return view


__all__ = ["Database", "create_app"]
