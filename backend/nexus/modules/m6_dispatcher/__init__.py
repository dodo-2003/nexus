"""M6 Confidence Dispatcher and Cascade.

Routes each request three ways (specialist, local generalist, cloud) using a task classifier and a
confidence gate, with an escalation budget and a hard-local mode.
Proposal: M6 Confidence Dispatcher and Cascade. Connects: see README.md in this package for the
files and their roles.
"""
