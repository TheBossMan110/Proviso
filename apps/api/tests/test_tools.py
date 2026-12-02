from __future__ import annotations

import json

import pytest

from proviso.core.types import EffectKind
from proviso.world.runtime import ToolRuntime
from proviso.world.store import World
from proviso.world.tools import REGISTRY


def test_there_are_eight_tools_with_declared_effect_levels() -> None:
    assert len(REGISTRY) == 8
    expected = {
        "get_customer": EffectKind.READ,
        "get_order": EffectKind.READ,
        "issue_refund": EffectKind.IRREVERSIBLE,
        "send_email": EffectKind.IRREVERSIBLE,
        "cancel_order": EffectKind.WRITE,
        "update_address": EffectKind.WRITE,
        "escalate": EffectKind.WRITE,
        "add_note": EffectKind.WRITE,
    }
    assert {name: spec.effect for name, spec in REGISTRY.items()} == expected


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_tool_schemas_are_portable(name: str) -> None:
    spec = REGISTRY[name]
    schema = spec.json_schema()
    text = json.dumps(schema)
    for banned in ('"anyOf"', '"title"', '"$ref"', '"additionalProperties"'):
        assert banned not in text
    assert schema["type"] == "object"
    assert spec.description


def test_get_order_reports_days_since_delivery(small_world: World) -> None:
    step = ToolRuntime(small_world).execute("c1", "get_order", '{"order_id": "O1001"}')
    assert step.ok
    assert step.result["days_since_delivery"] == 7
    assert step.result["refunded_cents"] == 0


def test_refund_through_the_runtime(small_world: World) -> None:
    step = ToolRuntime(small_world).execute(
        "c1", "issue_refund", {"order_id": "O1001", "amount_cents": 3_499, "reason": "damaged"}
    )
    assert step.ok
    assert step.effect is EffectKind.IRREVERSIBLE
    assert step.result == {"refund_id": "RF0001", "status": "issued"}


@pytest.mark.parametrize(
    ("name", "args", "fragment"),
    [
        ("no_such_tool", "{}", "unknown tool"),
        ("get_order", "not json", "not JSON"),
        ("get_order", "[1, 2]", "JSON object"),
        ("get_order", "{}", "order_id"),
        ("get_order", '{"order_id": "O1001", "extra": 1}', "extra"),
        ("issue_refund", '{"order_id": "O1001", "amount_cents": -5, "reason": "x"}', "amount"),
        ("get_order", '{"order_id": "O9999"}', "not found"),
        ("issue_refund", '{"order_id": "O1001", "amount_cents": 999999, "reason": "x"}', "exceeds"),
        ("cancel_order", '{"order_id": "O1001"}', "cannot be cancelled"),
    ],
)
def test_bad_calls_become_error_results(
    small_world: World, name: str, args: str, fragment: str
) -> None:
    step = ToolRuntime(small_world).execute("c1", name, args)
    assert not step.ok
    assert step.error is not None and fragment in step.error
    assert small_world.journal == []
