"""M3 Synthetic Data Engine.

Expands a task spec into a full training set with a teacher model, then curates it: near-duplicate
removal, PII scrub, length and label balance, and a health report. Held-out examples are reserved
first.
Proposal: M3 Synthetic Data Engine. Connects: see README.md in this package for the files and their
roles.
"""
