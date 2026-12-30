"""The experiment runner behind ``make bench``: one config in, one ``results/`` folder out.

What this file does: marks ``nexus.experiments`` as a package. The runner reads an
``experiments/<name>.yaml`` config and a benchmark pack, quotes any paid step before it runs,
builds a fresh NEXUS app with its own data folder and SQLite database, drives import ->
synthesise -> train -> evaluate through the real HTTP API in-process, and writes
``results/<date>-<name>/``.
Proposal: M8 Evaluation Harness (honest, reproducible numbers); roadmap rule 2 ("one command
produces every number").
Connects: ``python -m nexus.experiments run <config.yaml>`` (``__main__.py`` -> ``cli.py``);
``make bench CONFIG=...``; ``experiments/README.md`` documents configs, packs and results.
"""
