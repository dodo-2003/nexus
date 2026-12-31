"""M9 Sandbox, Policy Layer and Audit.

Executes model-generated code in a locked-down Docker container or, without Docker, a constrained
host subprocess (``NEXUS_SANDBOX_ISOLATION`` picks), applies an institutional policy (Study / Lab),
and writes a hash-chained audit log that can be verified.
Proposal: M9 Sandbox, Policy Layer and Audit. Connects: see README.md in this package for the files
and their roles.
"""
