"""Alembic runs this file for every command."""

from logging.config import fileConfig

from alembic import context

from app.database import engine
from app.tables import metadata

fileConfig(context.config.config_file_name, disable_existing_loggers=False)

if context.is_offline_mode():
    raise SystemExit("Run this without --sql. Aces always changes a real database.")

with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    # If any step fails, PostgreSQL undoes the whole upgrade.
    with context.begin_transaction():
        context.run_migrations()
