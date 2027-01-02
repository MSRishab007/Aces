"""The API addresses for money."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.chat.schemas import Number
from app.database import Database
from app.money import balances, service
from app.money.access import InExpense, InMoney
from app.money.schemas import (
    BalanceOut,
    EditExpense,
    EntryPage,
    ExpenseOut,
    ExpensePage,
    ExpenseWithHistory,
    NewExpense,
)

router = APIRouter(tags=["Money"])

Limit = Annotated[int, Query(ge=1, le=100)]


@router.get("/groups/{group_id}/expenses")
def list_expenses(
    access: InMoney,
    db: Database,
    deleted: bool = False,
    before: UUID | None = None,
    limit: Limit = 50,
) -> ExpensePage:
    """To see more, send the ID of the last expense as `before`."""
    return service.list_expenses(db, access, deleted, before, limit)


@router.post("/groups/{group_id}/expenses", status_code=201)
def add_expense(details: NewExpense, access: InMoney, db: Database) -> ExpenseOut:
    return service.add_expense(db, access, details)


@router.get("/expenses/{expense_id}")
def load_expense(found: InExpense, db: Database) -> ExpenseWithHistory:
    return service.load_expense(db, found)


@router.put("/expenses/{expense_id}")
def edit_expense(details: EditExpense, found: InExpense, db: Database) -> ExpenseOut:
    """Any member can edit. Every version is kept."""
    return service.edit_expense(db, found, details)


@router.delete("/expenses/{expense_id}")
def delete_expense(found: InExpense, db: Database) -> ExpenseOut:
    return service.delete_expense(db, found)


@router.post("/expenses/{expense_id}/restore")
def restore_expense(found: InExpense, db: Database) -> ExpenseOut:
    return service.restore_expense(db, found)


@router.get("/groups/{group_id}/balances")
def list_balances(access: InMoney, db: Database) -> list[BalanceOut]:
    return balances.list_balances(db, access)


@router.get("/groups/{group_id}/balances/{user_id}")
def list_entries(
    user_id: UUID, access: InMoney, db: Database, before: Number | None = None, limit: Limit = 50
) -> EntryPage:
    """Every change behind one person's balance."""
    return balances.list_entries(db, access, user_id, before, limit)
