"""Keeps the balances.

The current balances are saved, not worked out from every expense each time. Each change
adds its difference to them, and writes the same difference in the list of entries.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.groups.access import Access
from app.groups.models import Membership
from app.money.models import Balance, BalanceEntry, ExpenseVersion
from app.money.schemas import BalanceOut, EntryOut, EntryPage


def change(
    db: Session, group_id: UUID, amounts: dict[UUID, int], expense_id: UUID, version: int
) -> None:
    """Adds these amounts to the balances. The group must be locked, and the caller saves it."""
    amounts = {person: amount for person, amount in amounts.items() if amount}
    if sum(amounts.values()):
        raise RuntimeError("A change to balances must add up to zero")
    if not amounts:
        return
    now = datetime.now(UTC)
    db.add_all(
        BalanceEntry(
            group_id=group_id,
            user_id=person,
            amount=amount,
            expense_id=expense_id,
            version=version,
            created_at=now,
        )
        for person, amount in amounts.items()
    )
    add = insert(Balance).values(
        [{"group_id": group_id, "user_id": p, "amount": a} for p, a in amounts.items()]
    )
    db.execute(
        add.on_conflict_do_update(
            index_elements=[Balance.group_id, Balance.user_id],
            set_={"amount": Balance.amount + add.excluded.amount},
        )
    )


def list_balances(db: Session, access: Access) -> list[BalanceOut]:
    """Everyone in the group, and those who left without settling."""
    rows = db.execute(
        select(User.id, User.name, Balance.amount, Membership.left_at)
        .select_from(Membership)
        .join(User, User.id == Membership.user_id)
        .outerjoin(
            Balance,
            (Balance.group_id == Membership.group_id) & (Balance.user_id == Membership.user_id),
        )
        .where(Membership.group_id == access.group.id)
        .where(Membership.left_at.is_(None) | (Balance.amount != 0))
        .order_by(User.name, User.id)
    )
    return [
        BalanceOut(user_id=user_id, name=name, amount=amount or 0, in_group=left_at is None)
        for user_id, name, amount, left_at in rows
    ]


def list_entries(
    db: Session, access: Access, user_id: UUID, before: int | None, limit: int
) -> EntryPage:
    """What made up one person's balance."""
    group_id = access.group.id
    if not db.get(Membership, (group_id, user_id)):
        raise HTTPException(404, "Person not found")
    find = (
        select(BalanceEntry, ExpenseVersion.note, ExpenseVersion.action)
        .join(
            ExpenseVersion,
            (ExpenseVersion.expense_id == BalanceEntry.expense_id)
            & (ExpenseVersion.version == BalanceEntry.version),
        )
        .where(BalanceEntry.group_id == group_id, BalanceEntry.user_id == user_id)
    )
    if before is not None:
        find = find.where(BalanceEntry.id < before)
    rows = db.execute(find.order_by(BalanceEntry.id.desc()).limit(limit + 1)).all()
    balance = db.get(Balance, (group_id, user_id))
    return EntryPage(
        balance=balance.amount if balance else 0,
        entries=[
            EntryOut(
                id=entry.id,
                amount=entry.amount,
                expense_id=entry.expense_id,
                note=note,
                action=action,
                created_at=entry.created_at,
            )
            for entry, note, action in rows[:limit]
        ],
        has_more=len(rows) > limit,
    )
