"""Boolean connectives that work on plain Python values and on solver terms.

Policy rules are written once against ``Logic``. The runtime monitor reads them with
``CONCRETE`` on real actions; the prover reads the same rules with a Z3 backend on symbolic
actions. One spec, two readings, so the check that runs in production and the check that is
proved cannot drift apart.

Rules only use ``==``, ``!=``, ``<``, ``<=``, ``>``, ``>=``, ``+`` and ``-`` on values directly
(both Python and Z3 overload them) and go through ``Logic`` for everything Python spells with a
keyword: ``and``, ``or``, ``not`` and ``if``.
"""

from __future__ import annotations

from typing import Any, Protocol


class Logic(Protocol):
    def and_(self, *terms: Any) -> Any: ...
    def or_(self, *terms: Any) -> Any: ...
    def not_(self, term: Any) -> Any: ...
    def implies(self, premise: Any, conclusion: Any) -> Any: ...
    def ite(self, condition: Any, then: Any, otherwise: Any) -> Any: ...


def _strict(term: Any) -> bool:
    """Only real booleans. ``None`` or an int slipping into a rule is a spec bug, not 'false'."""
    if not isinstance(term, bool):
        raise TypeError(f"policy rule produced {type(term).__name__}, expected bool")
    return term


class ConcreteLogic:
    def and_(self, *terms: Any) -> bool:
        return all([_strict(t) for t in terms])  # evaluate all: every term must be well-typed

    def or_(self, *terms: Any) -> bool:
        return any([_strict(t) for t in terms])

    def not_(self, term: Any) -> bool:
        return not _strict(term)

    def implies(self, premise: Any, conclusion: Any) -> bool:
        return (not _strict(premise)) or _strict(conclusion)

    def ite(self, condition: Any, then: Any, otherwise: Any) -> Any:
        return then if _strict(condition) else otherwise


CONCRETE = ConcreteLogic()
