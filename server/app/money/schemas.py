"""What the app sends for money, and what it gets back. Every amount is in paise."""

from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self
import unicodedata
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from app.accounts.schemas import no_control_characters
from app.chat.schemas import Person
from app.chat.words import check_tags, tags_in

MOST = 1_00_00_000 * 100  # ₹1 crore, to catch typing mistakes
MOST_PEOPLE = 100


def _real_tags(names: list[str]) -> list[str]:
    names = [unicodedata.normalize("NFC", name) for name in names]
    if any(tags_in("#" + name) != [name] for name in names):
        raise ValueError("Tags can only have letters, numbers and _")
    return check_tags(tags_in(" ".join("#" + name for name in names)))


def _sensible_day(day: date) -> date:
    # One day extra, because it may already be tomorrow where the person is.
    if not date(2000, 1, 1) <= day <= datetime.now(UTC).date() + timedelta(days=1):
        raise ValueError("Choose today or an earlier day")
    return day


# Strict, so 12.5 or "500" is refused instead of being quietly changed.
Amount = Annotated[int, Field(strict=True, gt=0, le=MOST)]
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(no_control_characters),
]


class Split(StrEnum):
    EQUAL = "equal"
    EXACT = "exact"
    SHARES = "shares"


class Paid(BaseModel):
    user_id: UUID
    amount: Amount


class Owes(BaseModel):
    """Someone in the split. `amount` is only for exact, and `parts` only for shares."""

    user_id: UUID
    amount: Amount | None = None
    parts: Annotated[int, Field(strict=True, ge=1, le=1000)] | None = None


class ExpenseDetails(BaseModel):
    note: Note
    total: Amount
    currency: Literal["INR"] = "INR"
    spent_on: Annotated[date, AfterValidator(_sensible_day)]
    paid_by: Annotated[list[Paid], Field(min_length=1, max_length=MOST_PEOPLE)]
    split: Split
    split_among: Annotated[list[Owes], Field(min_length=1, max_length=MOST_PEOPLE)]
    # Without the #.
    tags: Annotated[list[str], AfterValidator(_real_tags)] = []

    @model_validator(mode="after")
    def _adds_up(self) -> Self:
        for people in (self.paid_by, self.split_among):
            if len({one.user_id for one in people}) < len(people):
                raise ValueError("The same person is there twice")
        if sum(one.amount for one in self.paid_by) != self.total:
            raise ValueError("What people paid doesn't add up to the total")
        for one in self.split_among:
            if (one.amount is not None) != (self.split == Split.EXACT):
                raise ValueError("Give each person an amount only when the split is exact")
            if (one.parts is not None) != (self.split == Split.SHARES):
                raise ValueError("Give each person parts only when splitting by shares")
        if self.split == Split.EXACT and sum(o.amount for o in self.split_among) != self.total:
            raise ValueError("The shares don't add up to the total")
        return self


class NewExpense(ExpenseDetails):
    # A new random ID for each expense. If sending fails, send it again with the same one.
    client_id: UUID


class EditExpense(ExpenseDetails):
    """The whole expense as it should be now."""

    # The version the person was looking at while editing.
    version: int


# ---------- what the app gets back ----------


class PaidOut(Person):
    amount: int


class OwesOut(Person):
    amount: int
    parts: int | None


class VersionOut(BaseModel):
    """An expense as it was after one change."""

    version: int
    action: str
    note: str
    total: int
    currency: str
    spent_on: date
    split: str
    paid_by: list[PaidOut]
    split_among: list[OwesOut]
    tags: list[str]
    changed_by: Person
    changed_at: datetime


class ExpenseOut(VersionOut):
    id: UUID
    group_id: UUID
    created_by: Person
    created_at: datetime
    deleted_at: datetime | None


class ExpenseWithHistory(ExpenseOut):
    # From the first version to the newest.
    history: list[VersionOut]


class ExpensePage(BaseModel):
    """The latest spending first."""

    expenses: list[ExpenseOut]
    has_more: bool


class BalanceOut(Person):
    # Above zero, they should get money back. Below zero, they owe it.
    amount: int
    # False for people who left without settling.
    in_group: bool


class EntryOut(BaseModel):
    """One line behind a balance."""

    id: int
    amount: int
    expense_id: UUID
    note: str
    action: str
    created_at: datetime


class EntryPage(BaseModel):
    """The newest first."""

    balance: int
    entries: list[EntryOut]
    has_more: bool
