"""The pluggable ML backends: ``mlx`` (Apple Silicon), ``torch`` (any OS) and ``mock`` (tests).

Proposal: plan section 3 decision "pluggable ML backends" (ADR 0003). Connects: all three
implement the Protocols in ``base.py``; ``select.py`` chooses one.
"""
