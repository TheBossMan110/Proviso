"""Transactional execution: buffer, check, commit, then dispatch side effects."""

from proviso.execution.invariants import check_state, check_transition
from proviso.execution.transaction import Transaction, TransactionClosed

__all__ = ["Transaction", "TransactionClosed", "check_state", "check_transition"]
