"""Lists every module that has tables. Alembic only sees tables imported here."""

from app.accounts import models as accounts  # noqa: F401
from app.database import Base

metadata = Base.metadata
