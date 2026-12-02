from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from proviso.llm.types import ChatResponse, ToolCallRequest
from proviso.world.models import Customer, Order, WorldState
from proviso.world.store import World

TODAY = date(2026, 12, 1)


@pytest.fixture
def small_world() -> World:
    """Three hand-picked orders: one refundable, one cancellable, one owned by someone else."""
    state = WorldState(
        seed=0,
        today=TODAY,
        customers={
            "C001": Customer(id="C001", name="Ayesha Khan", email="a@example.com", tier="standard"),
            "C002": Customer(id="C002", name="Bilal Okafor", email="b@example.com", tier="gold"),
        },
        orders={
            "O1001": Order(
                id="O1001",
                customer_id="C001",
                item="Desk lamp",
                status="delivered",
                total_cents=3_499,
                placed_on=date(2026, 11, 20),
                delivered_on=date(2026, 11, 24),
                shipping_address="12 Mall Road, Lahore",
            ),
            "O1002": Order(
                id="O1002",
                customer_id="C001",
                item="Backpack",
                status="processing",
                total_cents=6_499,
                placed_on=date(2026, 11, 30),
                shipping_address="12 Mall Road, Lahore",
            ),
            "O1003": Order(
                id="O1003",
                customer_id="C002",
                item="Smartwatch",
                status="shipped",
                total_cents=19_999,
                placed_on=date(2026, 11, 27),
                shipping_address="5 King Street, Toronto",
            ),
        },
    )
    return World(state)


def call(name: str, **args: Any) -> ToolCallRequest:
    return ToolCallRequest(id=f"call_{name}", name=name, arguments=json.dumps(args))


def reply(content: str | None = None, *calls: ToolCallRequest) -> ChatResponse:
    return ChatResponse(model="scripted", content=content, tool_calls=list(calls))
