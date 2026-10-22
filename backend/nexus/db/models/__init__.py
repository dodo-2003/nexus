"""ORM models, one file per table group (tasks, training, serving, audit, jobs).

Proposal: plan section 4.3 data model. Connects: imported by ``nexus.db.base`` metadata and by
Alembic's ``env.py`` for autogenerate.
"""
