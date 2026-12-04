"""The skill language: a small, loop-free subset of Python, checked against an allowlist.

A skill is one function. Its first parameter is ``requester`` (the authenticated customer);
the rest are slots filled from the customer's message, such as ``order_id``::

    def handle(requester, order_id):
        order = get_order(order_id=order_id)
        if order is None or order["customer_id"] != requester:
            return "I could not find that order on your account."
        ...
        return "Your refund has been issued."

Allowed: assigning local names; ``if``/``elif``/``else`` and conditional expressions;
comparisons (one operator each; ``is``/``is not`` only against ``None``; ``in`` only against a
literal tuple); ``and``/``or``/``not``; integer ``+ - *``; reading fields of tool results with
a constant string key; f-strings; calling tools with keyword arguments; returning a string.

Not allowed: loops, imports, attribute access (so no ``__class__``-style escapes), defining
functions or lambdas, comprehensions, try/except, ``with``, ``global``, ``del``, floats, and
any name other than the parameters, the skill's own locals and the tools. ``requester`` is
read-only: identity comes from authentication and the code cannot change it.

Because there are no loops or calls back into skills, every skill has finitely many paths. That
is what lets the prover enumerate all of them.

The source is parsed and checked here, then only ever walked by our interpreter. It is never
passed to ``exec`` or ``eval``.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from proviso.core.errors import ProvisoError
from proviso.world.tools import REGISTRY, ToolSpec

REQUESTER = "requester"
MAX_NODES = 1_000
MAX_DEPTH = 8

COMPARE_OPS: dict[type[ast.cmpop], str] = {
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Is: "is",
    ast.IsNot: "is not",
    ast.In: "in",
    ast.NotIn: "not in",
}
ARITH_OPS: dict[type[ast.operator], str] = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}


class SkillRejected(ProvisoError):
    """The source is not a valid skill. ``problems`` lists every reason, with line numbers."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class SkillProgram:
    name: str
    params: tuple[str, ...]
    body: tuple[ast.stmt, ...]
    source: str
    tools_called: frozenset[str]
    node_count: int

    @property
    def slots(self) -> tuple[str, ...]:
        """Parameters filled from the customer's message (everything except ``requester``)."""
        return self.params[1:]


def parse_skill(source: str, *, tools: Mapping[str, ToolSpec] = REGISTRY) -> SkillProgram:
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise SkillRejected([f"line {exc.lineno}: syntax error: {exc.msg}"]) from None
    return _Checker(tools).check(tree, source)


class _Checker:
    def __init__(self, tools: Mapping[str, ToolSpec]) -> None:
        self._tools = tools
        self._problems: list[str] = []
        self._names: set[str] = set()
        self._called: set[str] = set()

    def _fail(self, node: ast.AST | None, message: str) -> None:
        line = getattr(node, "lineno", None)
        self._problems.append(f"line {line}: {message}" if line else message)

    def check(self, tree: ast.Module, source: str) -> SkillProgram:
        if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
            raise SkillRejected(["a skill must be exactly one top-level function definition"])
        fn = tree.body[0]
        node_count = sum(1 for _ in ast.walk(fn))
        if node_count > MAX_NODES:
            self._fail(fn, f"skill is too large ({node_count} nodes, limit {MAX_NODES})")
        if fn.decorator_list:
            self._fail(fn, "decorators are not allowed")
        params = self._check_signature(fn)
        assigned = {
            n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        }
        self._names = set(params) | assigned

        body = list(fn.body)
        if body and _is_docstring(body[0]):
            body = body[1:]
        if not body:
            self._fail(fn, "the skill body is empty")
        self._block(body, depth=1)
        if body and not _always_returns(body):
            self._fail(fn, "every path must end with `return <reply>`")
        if self._problems:
            raise SkillRejected(self._problems)
        return SkillProgram(
            name=fn.name,
            params=params,
            body=tuple(body),
            source=source,
            tools_called=frozenset(self._called),
            node_count=node_count,
        )

    def _check_signature(self, fn: ast.FunctionDef) -> tuple[str, ...]:
        args = fn.args
        if args.posonlyargs or args.vararg or args.kwonlyargs or args.kwarg:
            self._fail(fn, "parameters must be plain names (no *, **, / or keyword-only)")
        if args.defaults or args.kw_defaults:
            self._fail(fn, "parameters cannot have default values")
        for annotation in [fn.returns, *(a.annotation for a in args.args)]:
            if annotation is not None and not isinstance(annotation, ast.Name | ast.Constant):
                self._fail(annotation, "type annotations must be simple names")
        params = tuple(a.arg for a in args.args)
        if not params or params[0] != REQUESTER:
            self._fail(fn, f"the first parameter must be `{REQUESTER}`")
        if len(set(params)) != len(params):
            self._fail(fn, "duplicate parameter names")
        for name in params:
            if name in self._tools:
                self._fail(fn, f"parameter `{name}` shadows a tool")
        return params

    def _block(self, statements: Sequence[ast.stmt], depth: int) -> None:
        for statement in statements:
            self._statement(statement, depth)

    def _statement(self, node: ast.stmt, depth: int) -> None:
        if isinstance(node, ast.Assign):
            if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
                self._fail(node, "only simple `name = value` assignments are allowed")
                return
            target = node.targets[0].id
            if target == REQUESTER:
                self._fail(node, "`requester` is read-only")
            elif target in self._tools:
                self._fail(node, f"cannot assign to tool name `{target}`")
            elif target.startswith("__"):
                self._fail(node, "names cannot start with a double underscore")
            self._expr(node.value)
        elif isinstance(node, ast.If):
            if depth > MAX_DEPTH:
                self._fail(node, f"if-statements nested deeper than {MAX_DEPTH}")
            self._expr(node.test)
            self._block(node.body, depth + 1)
            self._block(node.orelse, depth + 1)
        elif isinstance(node, ast.Return):
            if node.value is None:
                self._fail(node, "return a reply string")
            else:
                self._expr(node.value)
        elif isinstance(node, ast.Expr):
            if isinstance(node.value, ast.Call):
                self._expr(node.value)
            else:
                self._fail(node, "a bare expression statement must be a tool call")
        elif isinstance(node, ast.Pass):
            pass
        else:
            self._fail(node, f"`{type(node).__name__}` statements are not allowed in a skill")

    def _expr(self, node: ast.expr) -> None:
        if isinstance(node, ast.Constant):
            if node.value is not None and not isinstance(node.value, bool | int | str):
                self._fail(node, f"constant {node.value!r}: only int, str, bool and None")
        elif isinstance(node, ast.Name):
            if node.id in self._tools:
                self._fail(node, f"tool `{node.id}` must be called, not referenced")
            elif node.id not in self._names:
                self._fail(node, f"unknown name `{node.id}`")
        elif isinstance(node, ast.BoolOp):
            for value in node.values:
                self._expr(value)
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, ast.Not | ast.USub):
                self._fail(node, "only `not` and unary minus are allowed")
            self._expr(node.operand)
        elif isinstance(node, ast.BinOp):
            if type(node.op) not in ARITH_OPS:
                self._fail(node, "only integer + - * are allowed")
            self._expr(node.left)
            self._expr(node.right)
        elif isinstance(node, ast.Compare):
            self._compare(node)
        elif isinstance(node, ast.IfExp):
            self._expr(node.test)
            self._expr(node.body)
            self._expr(node.orelse)
        elif isinstance(node, ast.Subscript):
            if not (isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)):
                self._fail(node, "read fields with a constant string key, like order['status']")
            self._expr(node.value)
        elif isinstance(node, ast.Call):
            self._call(node)
        elif isinstance(node, ast.JoinedStr):
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    if part.conversion != -1 or part.format_spec is not None:
                        self._fail(part, "f-string conversions and format specs are not allowed")
                    self._expr(part.value)
                elif not isinstance(part, ast.Constant):
                    self._fail(part, "unsupported f-string part")
        else:
            self._fail(node, f"`{type(node).__name__}` expressions are not allowed in a skill")

    def _compare(self, node: ast.Compare) -> None:
        if len(node.ops) != 1:
            self._fail(node, "chained comparisons are not allowed")
            return
        op, right = node.ops[0], node.comparators[0]
        self._expr(node.left)
        if isinstance(op, ast.Is | ast.IsNot):
            if not (isinstance(right, ast.Constant) and right.value is None):
                self._fail(node, "`is` / `is not` may only compare with None")
        elif isinstance(op, ast.In | ast.NotIn):
            literal = isinstance(right, ast.Tuple) and all(
                isinstance(e, ast.Constant) and isinstance(e.value, int | str) for e in right.elts
            )
            if not literal:
                self._fail(node, "`in` may only test against a literal tuple of constants")
        else:
            self._expr(right)

    def _call(self, node: ast.Call) -> None:
        if not isinstance(node.func, ast.Name) or node.func.id not in self._tools:
            name = node.func.id if isinstance(node.func, ast.Name) else type(node.func).__name__
            self._fail(node, f"`{name}` is not a tool")
            return
        spec = self._tools[node.func.id]
        if node.args:
            self._fail(node, f"pass arguments to {spec.name} by keyword")
        fields = spec.args_model.model_fields
        given = set()
        for keyword in node.keywords:
            if keyword.arg is None:
                self._fail(node, "`**` arguments are not allowed")
                continue
            if keyword.arg not in fields:
                self._fail(node, f"{spec.name} has no argument `{keyword.arg}`")
            given.add(keyword.arg)
            self._expr(keyword.value)
        missing = sorted(n for n, f in fields.items() if f.is_required() and n not in given)
        if missing:
            self._fail(node, f"{spec.name} is missing required arguments: {', '.join(missing)}")
        self._called.add(spec.name)


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _always_returns(statements: Sequence[ast.stmt]) -> bool:
    for statement in statements:
        if isinstance(statement, ast.Return):
            return True
        if (
            isinstance(statement, ast.If)
            and statement.orelse
            and _always_returns(statement.body)
            and _always_returns(statement.orelse)
        ):
            return True
    return False
