"""The database tables for groups."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

Time = DateTime(timezone=True)

ADMIN, MEMBER = "admin", "member"


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(50))
    # The modules that are switched on, such as {photos,money}. Chat is always on.
    modules: Mapped[list[str]] = mapped_column(ARRAY(String(20)))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    # A deleted group is only hidden at first, so an admin can restore it.
    deleted_at: Mapped[datetime | None] = mapped_column(Time)


class Membership(Base):
    """One person in one group. The row stays when they leave, so their history is kept."""

    __tablename__ = "memberships"

    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(10))
    joined_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    # Empty while the person is in the group.
    left_at: Mapped[datetime | None] = mapped_column(Time)
    # The admin who removed them. Empty if they left by themselves, so they may return.
    removed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (
        CheckConstraint("role in ('admin', 'member')", name="role"),
        CheckConstraint("removed_by is null or left_at is not null", name="removed_people_have_left"),
        # Nobody keeps admin rights after leaving.
        CheckConstraint("left_at is null or role = 'member'", name="admins_have_not_left"),
    )


class Invite(Base):
    """A link that lets people join a group."""

    __tablename__ = "invites"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    # The random part of the link.
    code: Mapped[str] = mapped_column(String(32), unique=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(Time)
    cancelled_at: Mapped[datetime | None] = mapped_column(Time)
