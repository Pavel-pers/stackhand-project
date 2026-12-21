"""Stand verification, live measurement, and offline reconciliation runners for Group I.

Kept strictly separate from the core inference runtime so importing lightweight helpers
(``_artifacts``, ``_common``, ``o06_reconciliation``) never pulls ``stackhand.app``,
``stackhand.agents``, ``stackhand.handles``, or live stand CLI dependencies.
"""
