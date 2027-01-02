"""One version of an expense, as plain values that are easy to compare."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.money.models import Expense, ExpensePart, ExpenseVersion
from app.money.schemas import ExpenseDetails, Split
from app.money.split import by_parts


@dataclass
class Version:
    note: str
    total: int
    currency: str
    spent_on: date
    split: str
    tags: list[str]
    paid: dict[UUID, int]
    shares: dict[UUID, int]
    parts: dict[UUID, int]  # only when splitting by shares

    def people(self) -> set[UUID]:
        return self.paid.keys() | self.shares.keys()

    def effect(self) -> dict[UUID, int]:
        """What this does to each balance: what they paid, minus their own share."""
        return {p: self.paid.get(p, 0) - self.shares.get(p, 0) for p in self.people()}


def from_details(details: ExpenseDetails, expense_id: UUID, tags: list[str]) -> Version:
    among = details.split_among
    parts = {one.user_id: one.parts for one in among} if details.split == Split.SHARES else {}
    if details.split == Split.EXACT:
        shares = {one.user_id: one.amount for one in among}
    else:
        shares = by_parts(details.total, parts or {o.user_id: 1 for o in among}, expense_id)
    return Version(
        note=details.note,
        total=details.total,
        currency=details.currency,
        spent_on=details.spent_on,
        split=details.split.value,
        tags=tags,
        paid={one.user_id: one.amount for one in details.paid_by},
        shares=shares,
        parts=parts,
    )


def load_current(db: Session, expense: Expense) -> Version:
    row = db.get(ExpenseVersion, (expense.id, expense.version))
    found = db.scalars(
        select(ExpensePart).where(
            ExpensePart.expense_id == expense.id, ExpensePart.version == expense.version
        )
    ).all()
    return Version(
        note=row.note,
        total=row.total,
        currency=row.currency,
        spent_on=row.spent_on,
        split=row.split,
        tags=row.tags,
        paid={one.user_id: one.paid for one in found if one.paid},
        shares={one.user_id: one.share for one in found if one.share is not None},
        parts={one.user_id: one.parts for one in found if one.parts},
    )
