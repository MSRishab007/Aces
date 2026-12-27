"""The API addresses for chat."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.chat import service, tags
from app.chat.access import InMessage
from app.chat.schemas import (
    Changes,
    ChooseNotifications,
    EditMessage,
    Emoji,
    MarkRead,
    MessageOut,
    MessagePage,
    NewMessage,
    Number,
    Seen,
    TaggedMessages,
    TagOut,
)
from app.database import Database
from app.groups.access import InGroup

router = APIRouter(tags=["Chat"])

Limit = Annotated[int, Query(ge=1, le=100)]


@router.get("/groups/{group_id}/messages")
def load_messages(
    access: InGroup,
    db: Database,
    before: Number | None = None,
    limit: Limit = 50,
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


@router.get("/groups/{group_id}/read")
def list_seen(access: InGroup, db: Database) -> list[Seen]:
    """How far each person has read. The app uses it to show who has seen a message."""
    return service.list_seen(db, access)


@router.put("/groups/{group_id}/notifications", status_code=204)
def choose_notifications(details: ChooseNotifications, access: InGroup, db: Database) -> None:
    """Only for yourself. Nobody else can see your choice."""
    service.choose_notifications(db, access, details.notifications)


@router.patch("/messages/{message_id}")
def edit_message(details: EditMessage, found: InMessage, db: Database) -> MessageOut:
    """You can edit your own messages for 15 minutes."""
    return service.edit_message(db, found, details.text)


@router.delete("/messages/{message_id}", status_code=204)
def delete_message(found: InMessage, db: Database) -> None:
    """You can delete your own messages, and admins can delete anyone's."""
    service.delete_message(db, found)


@router.put("/messages/{message_id}/reactions/{emoji}")
def react(emoji: Emoji, found: InMessage, db: Database) -> MessageOut:
    """You can add several different emoji to one message."""
    return service.react(db, found, emoji)


@router.delete("/messages/{message_id}/reactions/{emoji}")
def remove_reaction(emoji: Emoji, found: InMessage, db: Database) -> MessageOut:
    return service.remove_reaction(db, found, emoji)


@router.get("/groups/{group_id}/tags")
def list_tags(access: InGroup, db: Database) -> list[TagOut]:
    """The most recently used tags come first."""
    return tags.list_tags(db, access)


@router.get("/groups/{group_id}/tags/{name}")
def load_tagged(
    name: str, access: InGroup, db: Database, before: Number | None = None, limit: Limit = 50
) -> TaggedMessages:
    """Everything with this tag. Send the name without the #."""
    return service.load_tagged(db, access, name, before, limit)
