"""Database layer: SQLAlchemy engine, declarative base, models and Alembic migrations.

Proposal: all modules persist here (plan section 4.3). Connects: ``engine.get_session`` is the
FastAPI dependency every router uses; ``models/`` holds one file per table group.
"""
