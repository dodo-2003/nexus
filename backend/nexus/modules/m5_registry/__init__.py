"""M5 Adapter Registry and Multi-Adapter Runtime.

Keeps one quantised base model resident, hot-swaps adapters per request, measures swap latency, and
stores adapter metadata with import and export.
Proposal: M5 Adapter Registry and Multi-Adapter Runtime. Connects: see README.md in this package for
the files and their roles.
"""
