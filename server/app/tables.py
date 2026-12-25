"""Lists every module that has tables. Alembic only sees tables imported here.

Add a line for each new module, such as:
    from app.accounts import models
"""

from app.database import Base

metadata = Base.metadata
