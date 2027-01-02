"""The rules for expenses.

Every change follows the same steps, and is saved all together or not at all:
lock the group, save a new version, change the balances by the difference, update the chat.
"""

from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat.schemas import Person
from app.chat.tags import use_tags
from app.groups.access import Access
from app.groups.models import Membership
from app.groups.service import lock_for
from app.money import balances
from app.money.access import ExpenseAccess, check_switched_on
from app.money.cards import post_card, update_card
from app.money.models import (
    ADDED,
    DELETED,
    EDITED,
    RESTORED,
    Expense,
    ExpensePart,
    ExpenseVersion,
)
from app.money.schemas import (
    EditExpense,
    ExpenseDetails,
    ExpenseOut,
    ExpensePage,
    ExpenseWithHistory,
    NewExpense,
    OwesOut,
    PaidOut,
    VersionOut,
)
from app.money.version import Version, from_details, load_current

# ---------- changing expenses ----------


def add_expense(db: Session, access: Access, details: NewExpense) -> ExpenseOut:
    _lock(db, access)
    sent_before = db.scalar(
        select(Expense).where(
            Expense.created_by == access.user.id, Expense.client_id == details.client_id
        )
    )
    if sent_before:
        if sent_before.group_id != access.group.id:
            raise HTTPException(409, "This expense was already added to another group")
        return show(db, [sent_before])[0]

    expense = Expense(
        id=uuid4(),
        group_id=access.group.id,
        version=0,
        created_by=access.user.id,
        client_id=details.client_id,
        created_at=datetime.now(UTC),
    )
    db.add(expense)
    db.flush()
    _save(db, access, expense, ADDED, None, _prepare(db, expense, details, already=set()))
    return show(db, [expense])[0]


def edit_expense(db: Session, found: ExpenseAccess, details: EditExpense) -> ExpenseOut:
    expense = _start_change(db, found)
    if expense.deleted_at:
        raise HTTPException(409, "This expense was deleted. Restore it first")
    before = load_current(db, expense)
    now = _prepare(db, expense, details, already=before.people())
    if now == before:
        # Nothing to do. Perhaps the app sent the same edit again after losing the network.
        db.rollback()
    elif details.version != expense.version:
        raise HTTPException(409, "Someone else changed this expense. Check it and try again")
    else:
        _save(db, found.access, expense, EDITED, before, now)
    return show(db, [expense])[0]


def delete_expense(db: Session, found: ExpenseAccess) -> ExpenseOut:
    """Undoes the expense's effect on balances. It can be restored at any time."""
    expense = _start_change(db, found)
    if not expense.deleted_at:
        expense.deleted_at = datetime.now(UTC)
        current = load_current(db, expense)
        _save(db, found.access, expense, DELETED, current, current)
    return show(db, [expense])[0]


def restore_expense(db: Session, found: ExpenseAccess) -> ExpenseOut:
    expense = _start_change(db, found)
    if expense.deleted_at:
        expense.deleted_at = None
        current = load_current(db, expense)
        _save(db, found.access, expense, RESTORED, current, current)
    return show(db, [expense])[0]


def _lock(db: Session, access: Access) -> None:
    """Money in one group changes one step at a time, and nobody joins or leaves meanwhile."""
    lock_for(db, access)
    check_switched_on(access.group)


def _start_change(db: Session, found: ExpenseAccess) -> Expense:
    _lock(db, found.access)
    db.refresh(found.expense)
    return found.expense


def _prepare(
    db: Session, expense: Expense, details: ExpenseDetails, already: set[UUID]
) -> Version:
    """Works out the shares, and checks the people.

    Someone who has left can stay in an expense that had them (`already`), so it can still
    be corrected. They can't be put in a new one.
    """
    tags = [tag.name for tag in use_tags(db, expense.group_id, details.tags)]
    version = from_details(details, expense.id, tags)
    members = db.scalars(
        select(Membership.user_id).where(
            Membership.group_id == expense.group_id, Membership.left_at.is_(None)
        )
    )
    if version.people() - set(members) - already:
        raise HTTPException(409, "Someone in this expense is not in the group")
    return version


def _save(
    db: Session,
    access: Access,
    expense: Expense,
    action: str,
    before: Version | None,
    now: Version,
) -> None:
    expense.version += 1
    db.add(
        ExpenseVersion(
            expense_id=expense.id,
            version=expense.version,
            action=action,
            note=now.note,
            total=now.total,
            currency=now.currency,
            split=now.split,
            spent_on=now.spent_on,
            tags=now.tags,
            changed_by=access.user.id,
            changed_at=datetime.now(UTC),
        )
    )
    db.flush()
    db.add_all(
        ExpensePart(
            expense_id=expense.id,
            version=expense.version,
            user_id=person,
            paid=now.paid.get(person, 0),
            share=now.shares.get(person),
            parts=now.parts.get(person),
        )
        for person in now.people()
    )

    old_effect = before.effect() if before and action in (EDITED, DELETED) else {}
    new_effect = now.effect() if action != DELETED else {}
    difference = {
        person: new_effect.get(person, 0) - old_effect.get(person, 0)
        for person in old_effect.keys() | new_effect.keys()
    }
    balances.change(db, expense.group_id, difference, expense.id, expense.version)

    same_money = before and (before.paid, before.shares) == (now.paid, now.shares)
    if action == EDITED and same_money:
        update_card(db, expense, now)
    else:
        affected = {person for person, amount in difference.items() if amount}
        post_card(db, expense, now, before, action, access.user.id, affected)
    db.commit()


# ---------- looking at expenses ----------


def list_expenses(
    db: Session, access: Access, deleted: bool, before: UUID | None, limit: int
) -> ExpensePage:
    order = tuple_(ExpenseVersion.spent_on, Expense.created_at, Expense.id)
    find = (
        select(Expense)
        .join(
            ExpenseVersion,
            (ExpenseVersion.expense_id == Expense.id)
            & (ExpenseVersion.version == Expense.version),
        )
        .where(Expense.group_id == access.group.id)
    )
    if before is not None:
        last = db.execute(find.with_only_columns(*order).where(Expense.id == before)).first()
        if not last:
            raise HTTPException(404, "Expense not found")
        find = find.where(order < tuple(last))
    find = find.where(Expense.deleted_at.is_not(None) if deleted else Expense.deleted_at.is_(None))
    found = db.scalars(
        find.order_by(
            ExpenseVersion.spent_on.desc(), Expense.created_at.desc(), Expense.id.desc()
        ).limit(limit + 1)
    ).all()
    return ExpensePage(expenses=show(db, found[:limit]), has_more=len(found) > limit)


def load_expense(db: Session, found: ExpenseAccess) -> ExpenseWithHistory:
    expense = found.expense
    versions = _versions(db, ExpenseVersion.expense_id == expense.id)
    history = [versions[key] for key in sorted(versions)]
    return ExpenseWithHistory(**show(db, [expense])[0].model_dump(), history=history)


def show(db: Session, expenses: list[Expense]) -> list[ExpenseOut]:
    if not expenses:
        return []
    versions = _versions(
        db,
        tuple_(ExpenseVersion.expense_id, ExpenseVersion.version).in_(
            [(expense.id, expense.version) for expense in expenses]
        ),
    )
    ids = {expense.created_by for expense in expenses}
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(ids))).all())
    return [
        ExpenseOut(
            **versions[expense.id, expense.version].model_dump(),
            id=expense.id,
            group_id=expense.group_id,
            created_by=Person(user_id=expense.created_by, name=names[expense.created_by]),
            created_at=expense.created_at,
            deleted_at=expense.deleted_at,
        )
        for expense in expenses
    ]


def _versions(db: Session, which: object) -> dict[tuple[UUID, int], VersionOut]:
    """Versions with their people, found in two queries however many there are."""
    people = defaultdict(list)
    rows = db.execute(
        select(ExpensePart, User.name)
        .join(
            ExpenseVersion,
            (ExpenseVersion.expense_id == ExpensePart.expense_id)
            & (ExpenseVersion.version == ExpensePart.version),
        )
        .join(User, User.id == ExpensePart.user_id)
        .where(which)
        .order_by(User.name, User.id)
    )
    for part, name in rows:
        people[part.expense_id, part.version].append((part, name))

    found = {}
    for row, changed_by in db.execute(
        select(ExpenseVersion, User.name).join(User, User.id == ExpenseVersion.changed_by).where(which)
    ):
        key = row.expense_id, row.version
        found[key] = VersionOut(
            version=row.version,
            action=row.action,
            note=row.note,
            total=row.total,
            currency=row.currency,
            spent_on=row.spent_on,
            split=row.split,
            paid_by=[
                PaidOut(user_id=p.user_id, name=name, amount=p.paid) for p, name in people[key] if p.paid
            ],
            split_among=[
                OwesOut(user_id=p.user_id, name=name, amount=p.share, parts=p.parts)
                for p, name in people[key]
                if p.share is not None
            ],
            tags=row.tags,
            changed_by=Person(user_id=row.changed_by, name=changed_by),
            changed_at=row.changed_at,
        )
    return found
