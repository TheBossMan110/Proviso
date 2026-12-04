"""The spec's connectives read as Z3 formulas. The rules themselves are unchanged."""

from __future__ import annotations

from typing import Any

import z3

from proviso.prover.symbolic import as_bool


class Z3Logic:
    def and_(self, *terms: Any) -> Any:
        return z3.And(*[as_bool(t) for t in terms]) if terms else z3.BoolVal(True)

    def or_(self, *terms: Any) -> Any:
        return z3.Or(*[as_bool(t) for t in terms]) if terms else z3.BoolVal(False)

    def not_(self, term: Any) -> Any:
        return z3.Not(as_bool(term))

    def implies(self, premise: Any, conclusion: Any) -> Any:
        return z3.Implies(as_bool(premise), as_bool(conclusion))

    def ite(self, condition: Any, then: Any, otherwise: Any) -> Any:
        return z3.If(as_bool(condition), then, otherwise)


Z3 = Z3Logic()
