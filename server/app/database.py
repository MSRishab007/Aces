"""The connection to PostgreSQL."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import MetaData, create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

# Neon gives a plain postgresql:// address. This tells SQLAlchemy to use Psycopg 3 with it.
url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql+psycopg")

engine = create_engine(
    url,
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


def get_session() -> Iterator[Session]:
    """Gives one request its own session, and always closes it afterwards."""
    with new_session() as session:
        yield session


# Any address that needs the database asks for `db: Database`.
Database = Annotated[Session, Depends(get_session)]
