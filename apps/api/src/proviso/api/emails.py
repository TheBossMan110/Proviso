"""Customer emails: rendered after commit, delivered from the outbox at most once.

A committed request leaves outbox rows behind (one per queued email), each with an idempotency
key ``{txn_id}:{email_id}``. A background dispatcher sends pending rows through Resend with that
key as the ``Idempotency-Key`` header, so a retry after a timeout cannot send twice. Rows with
no real recipient (demo personas use example.com addresses) are kept for the in-app inbox only.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
from dataclasses import dataclass
from datetime import UTC, timedelta

import httpx
from sqlalchemy import select

from proviso.api.db import Database, OutboxRow, utcnow
from proviso.world.models import OutboxEmail, WorldState

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class Provenance:
    """How the request was handled, for the footer of the email."""

    path: str  # compiled | agent
    skill_id: str | None
    policy: str


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def render(
    email: OutboxEmail, state: WorldState, reply: str | None, provenance: Provenance
) -> RenderedEmail:
    customer = state.customers.get(email.customer_id)
    order = state.orders.get(email.order_id) if email.order_id else None
    first = customer.name.split()[0] if customer else "there"
    item = order.item if order else "your order"
    ref = f"order {order.id} ({order.item})" if order else "your request"

    if email.template == "refund_issued" and order is not None:
        refunds = [r for r in state.refunds if r.order_id == order.id]
        amount = refunds[-1].amount_cents if refunds else order.refunded_cents
        subject = f"Your refund for {item} is on its way"
        lines = [
            f"We have refunded {_money(amount)} for {ref}.",
            "It will reach your original payment method within 3 to 5 business days.",
        ]
    elif email.template == "order_cancelled":
        subject = f"Order {email.order_id or ''} has been cancelled".replace("  ", " ")
        lines = [f"We have cancelled {ref}. You will not be charged for it."]
    elif email.template == "address_updated" and order is not None:
        subject = f"New shipping address for order {order.id}"
        lines = [f"We will ship {ref} to:", order.shipping_address]
    elif email.template == "escalation_opened":
        subject = "A specialist is looking into your request"
        lines = [
            f"Thanks for your patience. A member of our team will review {ref} "
            "and reply within one business day."
        ]
    else:
        subject = "About your request"
        lines = []
    if reply:
        lines += ["", reply]

    if provenance.path == "compiled":
        how = (
            f"Handled by the compiled skill {provenance.skill_id}, which a solver proved follows "
            f"policy {provenance.policy} for every input, with no AI model call."
        )
    else:
        how = (
            "Handled by the AI agent. Each of its actions was checked against policy "
            f"{provenance.policy} before it was committed."
        )
    text = "\n".join([f"Hi {first},", "", *lines, "", "Northwind Support", "", "--", how])
    paragraphs = "".join(
        f'<p style="margin:0 0 12px">{html.escape(line)}</p>' for line in lines if line
    )
    body = (
        '<div style="font-family:Inter,Segoe UI,Arial,sans-serif;max-width:560px;margin:0 auto;'
        'padding:32px 24px;color:#0f172a;line-height:1.55;font-size:15px">'
        f'<p style="margin:0 0 16px">Hi {html.escape(first)},</p>{paragraphs}'
        '<p style="margin:24px 0 0">Northwind Support</p>'
        '<hr style="border:none;border-top:1px solid #e2e8f0;margin:28px 0 12px">'
        f'<p style="margin:0;font-size:12px;color:#64748b">{html.escape(how)}</p></div>'
    )
    return RenderedEmail(subject=subject, text=text, html=body)


class EmailError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class ResendClient:
    URL = "https://api.resend.com/emails"

    def __init__(self, api_key: str, *, http: httpx.AsyncClient | None = None) -> None:
        self._key = api_key
        self._http = http or httpx.AsyncClient(timeout=20)

    async def send(
        self, *, sender: str, to: str, subject: str, text: str, body: str, idempotency_key: str
    ) -> str:
        try:
            response = await self._http.post(
                self.URL,
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Idempotency-Key": idempotency_key,
                },
                json={"from": sender, "to": [to], "subject": subject, "text": text, "html": body},
            )
        except httpx.HTTPError as exc:
            raise EmailError(f"network: {exc}", retryable=True) from exc
        if response.is_success:
            return str(response.json().get("id", ""))
        retryable = response.status_code == 429 or response.status_code >= 500
        raise EmailError(f"HTTP {response.status_code}: {response.text[:300]}", retryable=retryable)

    async def aclose(self) -> None:
        await self._http.aclose()


class OutboxDispatcher:
    """Sends pending outbox rows. Safe to run while requests keep committing."""

    def __init__(
        self, db: Database, client: ResendClient | None, sender: str, *, interval_s: float = 2.0
    ) -> None:
        self._db = db
        self._client = client
        self._sender = sender
        self._interval = interval_s
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def run_forever(self) -> None:
        while True:
            try:
                await self.drain()
            except Exception:  # keep dispatching; one bad row must not stop the loop
                log.exception("outbox dispatch failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._interval)
            self._wake.clear()

    async def drain(self) -> int:
        if self._client is None:
            return 0
        sent = 0
        async with self._db.session() as session:
            rows = (
                await session.scalars(
                    select(OutboxRow)
                    .where(OutboxRow.status == "pending")
                    .order_by(OutboxRow.id)
                    .limit(10)
                )
            ).all()
            for row in rows:
                due = row.next_attempt_at
                if due is not None and due.replace(tzinfo=due.tzinfo or UTC) > utcnow():
                    continue
                row.attempts += 1
                try:
                    if row.to_email is None:
                        raise EmailError("no recipient", retryable=False)
                    row.provider_id = await self._client.send(
                        sender=self._sender,
                        to=row.to_email,
                        subject=row.subject,
                        text=row.body_text,
                        body=row.body_html,
                        idempotency_key=row.idempotency_key,
                    )
                except EmailError as exc:
                    row.last_error = str(exc)
                    if not exc.retryable or row.attempts >= MAX_ATTEMPTS:
                        row.status = "failed"
                    else:
                        row.next_attempt_at = utcnow() + timedelta(seconds=2**row.attempts)
                else:
                    row.status = "sent"
                    row.sent_at = utcnow()
                    row.last_error = None
                    sent += 1
                await session.commit()
                await asyncio.sleep(0.6)  # Resend allows about 2 requests per second
        return sent

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
