"""Deterministic baseline analysis, GPU cost, comparability & ADR 008 subsystems.

Keep this package ``__init__`` lightweight (zero eager submodule imports) so offline
helpers and tests can import individual analysis modules without pulling heavier
report builders or CLI entrypoints.
"""

__all__: list[str] = []
