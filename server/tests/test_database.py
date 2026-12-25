from alembic import command
from sqlalchemy import text


def test_only_the_test_database_is_used(db):
    assert db.scalar(text("select current_database()")) == "aces_test"


def test_migrations_match_the_table_classes(database, alembic_config):
    """Fails if someone changes a table class but forgets to create a migration."""
    command.check(alembic_config)
