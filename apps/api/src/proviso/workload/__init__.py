"""Labelled workloads for recording reference runs and measuring every path."""

from proviso.workload.oracle import Score, acceptable_outcomes, policy_outcome, score
from proviso.workload.scenarios import SCENARIOS, Scenario, generate_workload

__all__ = [
    "SCENARIOS",
    "Scenario",
    "Score",
    "acceptable_outcomes",
    "generate_workload",
    "policy_outcome",
    "score",
]
