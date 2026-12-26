"""The database tables for accounts."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# Times are kept with their time zone, so they never depend on where the server runs.
Time = DateTime(timezone=True)


class User(Base):
    """One person. A row is created only after their email is confirmed."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(50))
    # Always lowercase, so Rahul@example.com and rahul@example.com are one account.
    # Emptied when the account is deleted, so the same email can be used again.
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    # Empty for people who only use Google.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # Google's own ID for the person. Empty for people who only use a password.
    google_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(Time)

    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_is_lowercase"),
        # An account that is in use has an email and at least one way to sign in.
        # A deleted one keeps only the name, for old expenses.
        CheckConstraint(
            "(deleted_at is null and email is not null"
            " and (password_hash is not null or google_id is not null))"
            " or (deleted_at is not null and email is null"
            " and password_hash is null and google_id is null)",
            name="active_or_deleted",
        ),
    )


class SignInSession(Base):
    """One signed-in device. Not to be confused with a database session."""

    __tablename__ = "sessions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # The real token is only on the person's device.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    device_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    last_used_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(Time)


class EmailCode(Base):
    """A code sent by email, to finish signing up or to reset a password."""

    __tablename__ = "email_codes"

    # The app that asked for the code gets this ID and must send it back with the code.
    # A code therefore works only for the request that created it.
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254))
    purpose: Mapped[str] = mapped_column(String(20))
    # Kept here until the email is confirmed. Used only for signing up.
    name: Mapped[str | None] = mapped_column(String(50))
    new_password_hash: Mapped[str | None] = mapped_column(String(255))
    code_hash: Mapped[str] = mapped_column(String(255))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(Time)
    used_at: Mapped[datetime | None] = mapped_column(Time)

    __table_args__ = (
        # Finds the latest code for an email, to limit how often one can be sent.
        Index(None, "email", "created_at"),
        CheckConstraint("email = lower(email)", name="email_is_lowercase"),
        CheckConstraint(
            "(purpose = 'sign_up' and name is not null and new_password_hash is not null)"
            " or (purpose = 'reset_password' and name is null and new_password_hash is null)",
            name="purpose_and_details",
        ),
    )


class FailedSignIn(Base):
    """One wrong password. Used to slow down guessing.

    There is no link to `users`, because emails without an account are counted too.
    Otherwise, a stranger could tell which emails have one.
    """

    __tablename__ = "failed_sign_ins"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())

    __table_args__ = (
        Index(None, "email", "created_at"),
        CheckConstraint("email = lower(email)", name="email_is_lowercase"),
    )
