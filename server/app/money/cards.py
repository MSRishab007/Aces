"""The expense cards in the chat.

Each change to the money posts a new card, and the card before it becomes a small line.
A card keeps a copy of what it shows, so the app can draw it without asking again.
"""

from uuid import UUID

from sqlalchemy.orm import Session

from app.chat import service as chat
from app.chat.kinds import NameOf, add_kind
from app.chat.models import Message
from app.money.models import ADDED, DELETED, EDITED, RESTORED, Expense
from app.money.split import rupees
from app.money.version import Version

EXPENSE = "expense"


def post_card(
    db: Session,
    expense: Expense,
    now: Version,
    before: Version | None,
    action: str,
    by: UUID,
    affected: set[UUID],
) -> None:
    """Posts a card for a change to the money. The people affected are alerted."""
    data = {"action": action, "current": True, **_copy(expense, now)}
    if action == EDITED:
        data["before"] = _copy(expense, before)
    old_card = expense.card_id
    card = chat.post(
        db,
        expense.group_id,
        EXPENSE,
        sender_id=by,
        linked_id=expense.id,
        data=data,
        tags=now.tags,
        for_people=affected,
    )
    expense.card_id = card.id
    if old_card:
        old = db.get(Message, old_card)
        # Only the newest card has the tags. Otherwise a tag would show the expense twice.
        chat.change_card(db, old_card, {**old.data, "current": False}, tags=[])


def update_card(db: Session, expense: Expense, now: Version) -> None:
    """For a change to only the note, date or tags. The money is the same, so no new card."""
    card = db.get(Message, expense.card_id)
    data = {**card.data, **_copy(expense, now), "edited": True}
    chat.change_card(db, card.id, data, tags=now.tags)


def _copy(expense: Expense, version: Version) -> dict:
    return {
        "version": expense.version,
        "note": version.note,
        "total": version.total,
        "currency": version.currency,
        "spent_on": version.spent_on.isoformat(),
        "split": version.split,
        "paid": {str(person): amount for person, amount in version.paid.items()},
        "shares": {str(person): amount for person, amount in version.shares.items()},
    }


def _sentence(card: Message, name: NameOf) -> str:
    data, who = card.data, name(card.sender_id)
    note, total = data["note"], rupees(data["total"])
    sentences = {
        ADDED: f"{who} added {note}: {total}",
        DELETED: f"{who} deleted {note} ({total})",
        RESTORED: f"{who} restored {note}: {total}",
    }
    if data["action"] in sentences:
        return sentences[data["action"]]
    if data["before"]["total"] != data["total"]:
        return f"{who} changed {note} from {rupees(data['before']['total'])} to {total}"
    return f"{who} changed who pays for {note} ({total})"


add_kind(EXPENSE, _sentence)
