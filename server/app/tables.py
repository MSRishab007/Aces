"""Lists every module that has tables. Alembic only sees tables imported here."""

from app.accounts import models as accounts  # noqa: F401
from app.chat import models as chat  # noqa: F401
from app.database import Base
from app.groups import models as groups  # noqa: F401
from app.money import models as money  # noqa: F401
from app.nicknames import models as nicknames  # noqa: F401

metadata = Base.metadata
