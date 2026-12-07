"""Research-only action comparison. No authorization or execution path.

Merged into the shared payoff engine: src/pmus_l5_payoff.compare_action is
the one implementation; this module re-exports it for existing callers.
"""
from src.pmus_l5_payoff import compare_action  # noqa: F401

__all__ = ["compare_action"]
