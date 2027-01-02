"""Decides who may use Money.

    access: InMoney    a member of a group where Money is switched on
    found: InExpense   the same, for one expense
"""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException

from app.accounts.signed_in import CurrentUser
from app.database import Database
from app.groups.access import Access, InGroup, in_group
from app.groups.models import Group
from app.groups.schemas import Module
from app.money.models import Expense


def check_switched_on(group: Group) -> None:
    if Module.MONEY not in group.modules:
        raise HTTPException(403, "Money is switched off in this group")


def in_money(access: InGroup) -> Access:
    check_switched_on(access.group)
    return access


InMoney = Annotated[Access, Depends(in_money)]


@dataclass
class ExpenseAccess:
    expense: Expense
    access: Access


def in_expense(expense_id: UUID, user: CurrentUser, db: Database) -> ExpenseAccess:
    expense = db.get(Expense, expense_id)
    access = None
    if expense:
        try:
            access = in_group(expense.group_id, user, db)
        except HTTPException:
            pass
    if not access:
        # The same answer whether it is missing or in someone else's group.
        raise HTTPException(404, "Expense not found")
    return ExpenseAccess(expense, in_money(access))


InExpense = Annotated[ExpenseAccess, Depends(in_expense)]
