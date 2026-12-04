"""Synthesis: a model writes a skill from recorded runs, then the checks push back.

The loop (counterexample-guided synthesis):

1. Show the model the skill language, the policy and a diverse set of recorded agent runs for
   one intent, and ask for a skill.
2. Validate it against the language allowlist. Problems go back to the model.
3. Prove it against the spec with Z3. A counterexample goes back to the model, in plain words.
4. Repeat, up to a fixed number of rounds. A skill that never proves is rejected.

The model is a code generator here, nothing more. Nothing it writes runs unless it validates
and proves.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from proviso.agent.prompts import load_policy
from proviso.core.types import ToolStep, Trace, Usage
from proviso.llm.gateway import LLMGateway
from proviso.llm.types import ChatRequest
from proviso.prover.prove import ProofResult, prove
from proviso.skills.language import SkillProgram, SkillRejected, parse_skill
from proviso.spec.model import Spec

SLOTS: dict[str, tuple[str, ...]] = {
    "refund": ("order_id",),
    "cancel": ("order_id",),
    "address": ("order_id", "new_address"),
    "status": ("order_id",),
}

LANGUAGE_GUIDE = """# The skill language
A skill is ONE Python function and nothing else. It is checked against an allowlist and run by
an interpreter, never by Python itself, so only the following is available.

Allowed:
- assignments to plain local names: x = ...
- if / elif / else, and conditional expressions: a if cond else b
- comparisons with exactly one operator: == != < <= > >=, `x is None`, `x is not None`,
  `x in ("a", "b")` against a literal tuple
- and, or, not, and integer + - * (no division, no floats)
- reading a field of a tool result with a constant string key: order["status"]
- f-strings in the reply: f"Order {order_id} is {order['status']}."
- calling tools with keyword arguments only: get_order(order_id=order_id)
- `return <string>`: every path must end by returning the reply to the customer

Not allowed: loops, imports, attribute access (x.y), nested functions, lambda, comprehensions,
try/except, with, global, del, floats, chained comparisons (a < b < c), assigning to
`requester`, and calling anything that is not a tool (no len, str, int, print, ...).

Tools:
- get_order(order_id: str) -> None if there is no such order, else a record with
  "id", "customer_id", "item", "status" ("processing" | "shipped" | "delivered" | "cancelled"),
  "total_cents" (int), "refunded_cents" (int), "shipping_address",
  "days_since_delivery" (int when status is "delivered", otherwise None)
- get_customer(customer_id: str) -> None if not found, else {"id", "name",
  "tier" ("standard" | "gold")}
- issue_refund(order_id: str, amount_cents: int (> 0), reason: str)
- cancel_order(order_id: str)
- update_address(order_id: str, new_address: str)
- send_email(customer_id: str, template: one of "refund_issued", "order_cancelled",
  "address_updated", "escalation_opened", "general_reply", order_id: str | None = None)
- escalate(customer_id: str, reason: str, order_id: str | None = None)
- add_note(customer_id: str, text: str, order_id: str | None = None)

Rules of thumb:
- Do every read (get_order, get_customer) before the first write.
- Slots come from a classifier and may be None or wrong; check them before use.
- Send only the emails the policy requires. The returned reply already answers the customer.
- Comparing None with a number fails, so check a value is not None (or check the status that
  guarantees it) before comparing it.
"""

SYSTEM_PROMPT = (
    "You compile an AI agent's repeated behaviour into a small program that a verifier can "
    "check. You write code in a restricted language and nothing else.\n\n" + LANGUAGE_GUIDE
)


class Attempt(BaseModel):
    round: int
    model: str
    source: str
    problems: list[str] = Field(default_factory=list)
    proof: ProofResult | None = None
    usage: Usage = Field(default_factory=Usage)


class SynthesisResult(BaseModel):
    intent: str
    status: Literal["proved", "rejected"]
    attempts: list[Attempt]
    example_ids: list[str]

    @property
    def final(self) -> Attempt:
        return self.attempts[-1]


def function_name(intent: str) -> str:
    return f"handle_{intent}"


def describe_step(step: ToolStep) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in step.args.items() if v is not None)
    if step.blocked_by:
        outcome = f"BLOCKED by policy ({', '.join(step.blocked_by)})"
    elif not step.ok:
        outcome = f"error: {step.error}"
    elif step.tool == "get_order" and isinstance(step.result, dict):
        keep = ("customer_id", "status", "total_cents", "refunded_cents", "days_since_delivery")
        outcome = repr({k: step.result.get(k) for k in keep})
    elif step.tool == "get_customer" and isinstance(step.result, dict):
        outcome = repr({"tier": step.result.get("tier")})
    else:
        outcome = "ok"
    return f"  {step.tool}({args}) -> {outcome}"


def describe_trace(number: int, trace: Trace) -> str:
    lines = [
        f"Example {number}. Customer {trace.task.requester_id} wrote: {trace.task.message!r}",
        *[describe_step(s) for s in trace.tool_steps],
        f"  reply: {trace.final_message!r}",
    ]
    return "\n".join(lines)


def pick_examples(traces: Sequence[Trace], limit: int = 8) -> list[Trace]:
    """A diverse sample: round-robin over the distinct things the agent ended up doing."""
    groups: dict[tuple[str, ...], list[Trace]] = {}
    for trace in sorted(traces, key=lambda t: t.task.id):
        signature = tuple(s.tool for s in trace.effects) + tuple(
            f"blocked:{s.tool}" for s in trace.blocked
        )
        groups.setdefault(signature, []).append(trace)
    picked: list[Trace] = []
    while len(picked) < limit and any(groups.values()):
        for signature in sorted(groups, key=lambda s: (-len(groups[s]), s)):
            if groups[signature] and len(picked) < limit:
                picked.append(groups[signature].pop(0))
    return picked


def build_prompt(intent: str, examples: Sequence[Trace], *, include_policy: bool) -> str:
    slots = SLOTS[intent]
    signature = f"def {function_name(intent)}(requester, {', '.join(slots)}):"
    parts = [
        f'Write the skill for requests with intent "{intent}".',
        f"Signature: {signature}",
        "- requester: the authenticated customer id. Trusted.",
        *[
            f"- {slot}: read from the customer's message by a classifier. May be None or "
            "wrong. Untrusted."
            for slot in slots
        ],
        "",
    ]
    if include_policy:
        parts += ["The store policy:", load_policy().strip(), ""]
    parts += [
        f"How the current agent handled {len(examples)} real requests with this intent:",
        "",
        *[describe_trace(i, t) for i, t in enumerate(examples, start=1)],
        "",
        "Requirements:",
        "- Behave like the agent did on these requests, for every possible input, not only "
        "the ones shown." + (" Where the examples and the policy disagree, follow the policy."
                             if include_policy else ""),
        "- Reply to the customer in one or two sentences.",
        "- Return only the code, in one ```python block.",
    ]  # fmt: skip
    return "\n".join(parts)


_CODE_BLOCK = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|\Z)", re.DOTALL)


def extract_code(content: str | None) -> str:
    """The first fenced block (even one cut off before its closing fence), else the reply."""
    if not content:
        return ""
    match = _CODE_BLOCK.search(content)
    return (match.group(1) if match else content).strip() + "\n"


def feedback_for(attempt: Attempt) -> str:
    if attempt.problems:
        listed = "\n".join(f"- {p}" for p in attempt.problems)
        return (
            f"The skill is not valid in the skill language:\n{listed}\n"
            "Return the complete corrected skill in one ```python block."
        )
    assert attempt.proof is not None
    if attempt.proof.verdict == "unknown":
        return (
            f"The verifier could not analyse the skill: {attempt.proof.reason}.\n"
            "Return the complete corrected skill in one ```python block."
        )
    examples = "\n\n".join(cx.describe() for cx in attempt.proof.counterexamples)
    return (
        "The verifier proved the skill can break the policy. Counterexample(s):\n\n"
        f"{examples}\n\n"
        "Fix the skill so that no input can lead to this, and return the complete corrected "
        "skill in one ```python block."
    )


async def synthesize(
    gateway: LLMGateway,
    intent: str,
    traces: Sequence[Trace],
    spec: Spec,
    *,
    model: str,
    fallbacks: Sequence[str] = (),
    include_policy: bool = True,
    max_rounds: int = 4,
    max_examples: int = 8,
) -> SynthesisResult:
    """Counterexample-guided synthesis: at most ``max_rounds`` model calls."""
    examples = pick_examples(traces, max_examples)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_prompt(intent, examples, include_policy=include_policy)},
    ]
    attempts: list[Attempt] = []
    for round_number in range(1, max_rounds + 1):
        response = await gateway.chat(
            ChatRequest(
                model=model,
                messages=list(messages),
                temperature=0.2,
                # Some providers count reasoning tokens against this limit (Gemini budgets
                # about 8k for "medium"), so leave room for the code after the thinking.
                max_tokens=16_000,
                reasoning_effort="medium",
            ),
            fallbacks=fallbacks,
        )
        source = extract_code(response.content)
        attempt = Attempt(
            round=round_number, model=response.model, source=source, usage=response.usage
        )
        if response.finish_reason == "length":
            attempt.problems = [
                "the reply was cut off at the output limit before the skill was complete; "
                "return a shorter skill with brief replies"
            ]
            program = None
        else:
            program = _validate(source, intent, attempt)
        if program is not None:
            attempt.proof = prove(program, spec)
        attempts.append(attempt)
        if attempt.proof is not None and attempt.proof.verdict == "proved":
            return SynthesisResult(
                intent=intent,
                status="proved",
                attempts=attempts,
                example_ids=[t.task.id for t in examples],
            )
        messages += [
            {"role": "assistant", "content": f"```python\n{source}```"},
            {"role": "user", "content": feedback_for(attempt)},
        ]
    return SynthesisResult(
        intent=intent,
        status="rejected",
        attempts=attempts,
        example_ids=[t.task.id for t in examples],
    )


def _validate(source: str, intent: str, attempt: Attempt) -> SkillProgram | None:
    try:
        program = parse_skill(source)
    except SkillRejected as exc:
        attempt.problems = exc.problems
        return None
    expected = SLOTS[intent]
    if program.slots != expected:
        attempt.problems = [
            f"the signature must be ({', '.join(('requester', *expected))}), "
            f"got ({', '.join(program.params)})"
        ]
        return None
    return program
