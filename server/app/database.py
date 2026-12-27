"""The connection to PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Annotated

from fastapi import Depends
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import MetaData, create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

# Neon gives a plain postgresql:// address. This tells SQLAlchemy to use Psycopg 3 with it.
url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql+psycopg")

# How many requests can use the database at the same moment. The others wait their turn.
# This must stay below 40, the number of workers FastAPI has for ordinary functions.
CONNECTIONS = 15

engine = create_engine(
    url,
    pool_size=CONNECTIONS,
    max_overflow=0,
    # Neon closes connections when it goes to sleep, so check each one before using it.
    pool_pre_ping=True,
    connect_args={"connect_timeout": 15},
)
new_session = sessionmaker(engine)


class Base(DeclarativeBase):
    """Every table class is based on this, so Alembic can find them all."""

    # Gives indexes and rules predictable names, so a later migration can change them.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


_turns = asyncio.Semaphore(CONNECTIONS)


async def wait_for_turn() -> AsyncIterator[None]:
    """Lets only as many requests through as there are connections.

    A request keeps its connection between steps, such as checking who is signed in and
    then doing the work. If more requests started than there are connections, they could
    keep every worker busy waiting, and the requests holding a connection could not finish.
    Waiting here is async, so it doesn't use up a worker.
    """
    async with _turns:
        yield


def get_session(_: Annotated[None, Depends(wait_for_turn, scope="function")]) -> Iterator[Session]:
    """Gives one request its own session, and always closes it afterwards."""
    with new_session() as session:
        yield session


# Any address that needs the database asks for `db: Database`.
# "function" means the connection is given back before the reply is sent, so a slow phone
# or a slow email service can't hold on to it.
Database = Annotated[Session, Depends(get_session, scope="function")]


async def use_database[T](work: Callable[..., T], *args: object) -> T:
    """Runs work(db, *args) from async code, in another thread so nothing else has to wait."""

    def run() -> T:
        with new_session() as session:
            return work(session, *args)

    async with _turns:
        return await run_in_threadpool(run)
