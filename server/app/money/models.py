"""The database tables for money. Every amount is a whole number of paise: ₹1 is 100."""

from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

Time = DateTime(timezone=True)

ADDED, EDITED, DELETED, RESTORED = "added", "edited", "deleted", "restored"


class Expense(Base):
    """One expense. What it says is in its versions, and `version` is the one that counts."""

    __tablename__ = "expenses"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(server_default="1")
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # Made by the app, so sending the same expense again doesn't add a second one.
    client_id: Mapped[UUID] = mapped_column()
    # The newest card in the chat. Older cards only say that the expense was changed.
    card_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(Time)

    __table_args__ = (
        Index(None, "created_by", "client_id", unique=True),
        Index(None, "card_id"),
    )


class ExpenseVersion(Base):
    """The expense after each change. Versions are only added, never changed or removed."""

    __tablename__ = "expense_versions"

    expense_id: Mapped[UUID] = mapped_column(
        ForeignKey("expenses.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True)
    # added, edited, deleted or restored.
    action: Mapped[str] = mapped_column(String(10))
    note: Mapped[str] = mapped_column(String(100))
    total: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    # equal, exact or shares.
    split: Mapped[str] = mapped_column(String(10))
    # The day the money was spent, which can be earlier than the day it was added.
    spent_on: Mapped[date] = mapped_column()
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(30)))
    changed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[datetime] = mapped_column(Time)

    __table_args__ = (
        CheckConstraint("total > 0", name="total_above_zero"),
        CheckConstraint("split in ('equal', 'exact', 'shares')", name="split"),
        CheckConstraint("action in ('added', 'edited', 'deleted', 'restored')", name="action"),
    )


class ExpensePart(Base):
    """One person in one version: what they paid, and what they should have paid."""

    __tablename__ = "expense_parts"

    expense_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    paid: Mapped[int] = mapped_column(BigInteger)
    # Empty for someone who paid but is not part of the split.
    share: Mapped[int | None] = mapped_column(BigInteger)
    # The 2 in a 2:1:1 split.
    parts: Mapped[int | None] = mapped_column()

    __table_args__ = (
        ForeignKeyConstraint(
            ["expense_id", "version"],
            ["expense_versions.expense_id", "expense_versions.version"],
            ondelete="CASCADE",
        ),
        CheckConstraint("paid >= 0 and share >= 0", name="not_below_zero"),
        CheckConstraint("paid > 0 or share is not null", name="paid_or_shares"),
    )


class Balance(Base):
    """What each person is owed (above zero) or owes (below zero) in a group."""

    __tablename__ = "balances"

    group_id: Mapped[UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    amount: Mapped[int] = mapped_column(BigInteger)


class BalanceEntry(Base):
    """Every change to a balance, like the lines in a bank book.

    Entries are only added. A person's entries always add up to their balance, and the
    entries of one change always add up to zero.
    """

    __tablename__ = "balance_entries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    # The change that caused it.
    expense_id: Mapped[UUID] = mapped_column()
    version: Mapped[int] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(Time)

    __table_args__ = (
        ForeignKeyConstraint(
            ["expense_id", "version"],
            ["expense_versions.expense_id", "expense_versions.version"],
            ondelete="CASCADE",
        ),
        Index(None, "group_id", "user_id", "id"),
        Index(None, "expense_id", "version"),
        CheckConstraint("amount <> 0", name="not_zero"),
    )
