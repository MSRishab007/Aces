import asyncio
from typing import Annotated

from alembic import command
from fastapi import Depends, FastAPI
import httpx
from sqlalchemy import text

from app.database import Database


def test_only_the_test_database_is_used(db):
    assert db.scalar(text("select current_database()")) == "aces_test"


def test_migrations_match_the_table_classes(database, alembic_config):
    """Fails if someone changes a table class but forgets to create a migration."""
    command.check(alembic_config)


def test_many_requests_at_once_do_not_block_each_other(database):
    """More requests than workers and connections. Each needs the database in several steps.

    Without the turns in `get_session`, the workers all wait for a connection while the
    requests that hold one wait for a worker, and nothing moves until they give up.
    """
    app = FastAPI()

    def first(db: Database) -> int:
        return db.scalar(text("select 1"))

    def second(db: Database, one: Annotated[int, Depends(first)]) -> int:
        return one + db.scalar(text("select 1"))

    @app.get("/")
    def last(db: Database, two: Annotated[int, Depends(second)]) -> int:
        return two + db.scalar(text("select 1"))

    async def send_many():
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await asyncio.gather(*(client.get("/") for _ in range(150)))

    replies = asyncio.run(asyncio.wait_for(send_many(), timeout=25))
    assert [r.json() for r in replies] == [3] * 150
