"""A tree-walking interpreter for validated skills.

The walker knows only the language's control flow. Everything that depends on what a value
*is* goes through a ``Domain``:

- ``ConcreteDomain`` (here) runs a skill for real, on real values, through a transaction.
- The prover's symbolic domain runs the very same walker on solver terms. There, deciding a
  branch forks the path, so walking every fork enumerates every path of the skill.

Sharing one walker means the program that is proved is the program that runs.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol

from proviso.core.errors import ProvisoError
from proviso.skills.language import ARITH_OPS, COMPARE_OPS, SkillProgram


class SkillError(ProvisoError):
    """A skill could not finish. The request falls back to the agent; nothing was committed."""


class SkillRuntimeError(SkillError):
    """The skill did something the language does not allow at runtime (a type error, etc.)."""


class SkillAborted(SkillError):
    """A write failed or was blocked by the policy monitor."""


class Domain(Protocol):
    def constant(self, value: Any) -> Any: ...
    def truth(self, value: Any) -> bool: ...
    def not_(self, value: Any) -> Any: ...
    def negate(self, value: Any) -> Any: ...
    def compare(self, op: str, left: Any, right: Any) -> Any: ...
    def arith(self, op: str, left: Any, right: Any) -> Any: ...
    def member(self, value: Any, options: tuple[Any, ...]) -> Any: ...
    def field(self, record: Any, key: str) -> Any: ...
    def format(self, parts: list[Any]) -> Any: ...
    def call(self, tool: str, kwargs: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class _Return:
    value: Any


class Interpreter:
    def __init__(self, program: SkillProgram, domain: Domain, *, max_steps: int = 10_000) -> None:
        self._program = program
        self._domain = domain
        self._max_steps = max_steps
        self._steps = 0

    def run(self, arguments: Mapping[str, Any]) -> Any:
        if set(arguments) != set(self._program.params):
            raise SkillRuntimeError(
                f"skill takes {list(self._program.params)}, got {sorted(arguments)}"
            )
        env = dict(arguments)
        result = self._block(self._program.body, env)
        if result is None:
            raise SkillRuntimeError("skill finished without returning a reply")
        return result.value

    def _tick(self) -> None:
        self._steps += 1
        if self._steps > self._max_steps:
            raise SkillRuntimeError("step budget exceeded")

    def _block(
        self, statements: tuple[ast.stmt, ...] | list[ast.stmt], env: dict[str, Any]
    ) -> _Return | None:
        for statement in statements:
            result = self._statement(statement, env)
            if result is not None:
                return result
        return None

    def _statement(self, node: ast.stmt, env: dict[str, Any]) -> _Return | None:
        self._tick()
        if isinstance(node, ast.Assign):
            target = node.targets[0]
            assert isinstance(target, ast.Name)
            env[target.id] = self._expr(node.value, env)
            return None
        if isinstance(node, ast.If):
            taken = node.body if self._domain.truth(self._expr(node.test, env)) else node.orelse
            return self._block(taken, env)
        if isinstance(node, ast.Return):
            assert node.value is not None
            return _Return(self._expr(node.value, env))
        if isinstance(node, ast.Expr):
            self._expr(node.value, env)
            return None
        if isinstance(node, ast.Pass):
            return None
        raise SkillRuntimeError(f"unexpected statement {type(node).__name__}")

    def _expr(self, node: ast.expr, env: dict[str, Any]) -> Any:
        self._tick()
        d = self._domain
        if isinstance(node, ast.Constant):
            return d.constant(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise SkillRuntimeError(f"line {node.lineno}: `{node.id}` used before assignment")
            return env[node.id]
        if isinstance(node, ast.BoolOp):
            # Python semantics: return the first operand that decides the result.
            is_and = isinstance(node.op, ast.And)
            value: Any = None
            for operand in node.values:
                value = self._expr(operand, env)
                if d.truth(value) != is_and:
                    return value
            return value
        if isinstance(node, ast.UnaryOp):
            operand = self._expr(node.operand, env)
            return d.not_(operand) if isinstance(node.op, ast.Not) else d.negate(operand)
        if isinstance(node, ast.BinOp):
            return d.arith(
                ARITH_OPS[type(node.op)], self._expr(node.left, env), self._expr(node.right, env)
            )
        if isinstance(node, ast.Compare):
            op = COMPARE_OPS[type(node.ops[0])]
            left = self._expr(node.left, env)
            right_node = node.comparators[0]
            if op in ("in", "not in"):
                assert isinstance(right_node, ast.Tuple)
                options = tuple(e.value for e in right_node.elts if isinstance(e, ast.Constant))
                found = d.member(left, options)
                return d.not_(found) if op == "not in" else found
            return d.compare(op, left, self._expr(right_node, env))
        if isinstance(node, ast.IfExp):
            taken = node.body if d.truth(self._expr(node.test, env)) else node.orelse
            return self._expr(taken, env)
        if isinstance(node, ast.Subscript):
            assert isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)
            return d.field(self._expr(node.value, env), node.slice.value)
        if isinstance(node, ast.Call):
            assert isinstance(node.func, ast.Name)
            kwargs = {kw.arg: self._expr(kw.value, env) for kw in node.keywords if kw.arg}
            return d.call(node.func.id, kwargs)
        if isinstance(node, ast.JoinedStr):
            parts = [
                self._expr(part.value, env)
                if isinstance(part, ast.FormattedValue)
                else d.constant(part.value if isinstance(part, ast.Constant) else "")
                for part in node.values
            ]
            return d.format(parts)
        raise SkillRuntimeError(f"unexpected expression {type(node).__name__}")


class ToolPort(Protocol):
    """Where a skill's tool calls go. In production: the request's transaction."""

    def call(self, tool: str, kwargs: dict[str, Any]) -> Any: ...


_SCALARS = (str, int, bool, type(None))


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class ConcreteDomain:
    """Real values: str, int, bool, None and read-only tool results."""

    def __init__(self, port: ToolPort) -> None:
        self._port = port

    def constant(self, value: Any) -> Any:
        return value

    def truth(self, value: Any) -> bool:
        if isinstance(value, (*_SCALARS, Mapping)):
            return bool(value)
        raise SkillRuntimeError(f"cannot use {type(value).__name__} as a condition")

    def not_(self, value: Any) -> Any:
        return not self.truth(value)

    def negate(self, value: Any) -> Any:
        if not _int(value):
            raise SkillRuntimeError(f"cannot negate {type(value).__name__}")
        return -value

    def compare(self, op: str, left: Any, right: Any) -> Any:
        if op in ("is", "is not"):
            return (left is None) == (op == "is")
        if op in ("==", "!="):
            if not (isinstance(left, _SCALARS) and isinstance(right, _SCALARS)):
                raise SkillRuntimeError("only scalars can be compared with == or !=")
            return (left == right) == (op == "==")
        if not (_int(left) and _int(right)):
            raise SkillRuntimeError(
                f"cannot order {type(left).__name__} {op} {type(right).__name__}"
            )
        match op:
            case "<":
                return left < right
            case "<=":
                return left <= right
            case ">":
                return left > right
            case ">=":
                return left >= right
        raise SkillRuntimeError(f"unknown comparison {op}")

    def arith(self, op: str, left: Any, right: Any) -> Any:
        if not (_int(left) and _int(right)):
            raise SkillRuntimeError(f"cannot do {type(left).__name__} {op} {type(right).__name__}")
        match op:
            case "+":
                return left + right
            case "-":
                return left - right
            case "*":
                return left * right
        raise SkillRuntimeError(f"unknown operator {op}")

    def member(self, value: Any, options: tuple[Any, ...]) -> Any:
        if not isinstance(value, _SCALARS):
            raise SkillRuntimeError("only scalars can be tested with `in`")
        return value in options

    def field(self, record: Any, key: str) -> Any:
        if not isinstance(record, Mapping):
            raise SkillRuntimeError(f"cannot read [{key!r}] from {type(record).__name__}")
        if key not in record:
            raise SkillRuntimeError(f"record has no field {key!r}")
        return record[key]

    def format(self, parts: list[Any]) -> Any:
        for part in parts:
            if not isinstance(part, _SCALARS):
                raise SkillRuntimeError(f"cannot put {type(part).__name__} in a reply")
        return "".join("" if p is None else str(p) for p in parts)

    def call(self, tool: str, kwargs: dict[str, Any]) -> Any:
        result = self._port.call(tool, kwargs)
        return MappingProxyType(dict(result)) if isinstance(result, Mapping) else result
