"""The API addresses for chat."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.chat import service
from app.chat.access import InMessage
from app.chat.schemas import (
    Changes,
    EditMessage,
    MarkRead,
    MessageOut,
    MessagePage,
    NewMessage,
    Number,
)
from app.database import Database
from app.groups.access import InGroup

router = APIRouter(tags=["Chat"])


@router.get("/groups/{group_id}/messages")
def load_messages(
    access: InGroup,
    db: Database,
    before: Number | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MessagePage:
    """The newest messages. To scroll up, send the oldest message's ID as `before`."""
    return service.load_messages(db, access, before, limit)


@router.get("/groups/{group_id}/changes")
def load_changes(since: Number, access: InGroup, db: Database) -> Changes:
    """Everything missed while offline: new, edited and deleted messages."""
    return service.load_changes(db, access, since)


@router.post("/groups/{group_id}/messages", status_code=201)
def send_message(details: NewMessage, access: InGroup, db: Database) -> MessageOut:
    """Safe to send again with the same `client_id`. The message is saved only once."""
    return service.send_message(db, access, details)


@router.put("/groups/{group_id}/read", status_code=204)
def mark_read(details: MarkRead, access: InGroup, db: Database) -> None:
    service.mark_read(db, access, details.message_id)


@router.patch("/messages/{message_id}")
def edit_message(details: EditMessage, found: InMessage, db: Database) -> MessageOut:
    """You can edit your own messages for 15 minutes."""
    return service.edit_message(db, found, details.text)


@router.delete("/messages/{message_id}", status_code=204)
def delete_message(found: InMessage, db: Database) -> None:
    """You can delete your own messages, and admins can delete anyone's."""
    service.delete_message(db, found)
