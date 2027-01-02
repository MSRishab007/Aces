"""The database table for nicknames."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Nickname(Base):
    """What one person calls another. Only the owner ever sees it."""

    __tablename__ = "nicknames"

    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    nickname: Mapped[str] = mapped_column(String(50))

    __table_args__ = (CheckConstraint("owner_id <> person_id", name="not_yourself"),)
