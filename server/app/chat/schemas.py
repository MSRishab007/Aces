"""What the app sends for chat, and what it gets back."""

from datetime import datetime
from typing import Annotated
import unicodedata
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints


def _printable(text: str) -> str:
    if any(unicodedata.category(letter) == "Cc" and letter not in "\n\t" for letter in text):
        raise ValueError("Remove the special characters")
    return text


MessageText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
    AfterValidator(_printable),
]
# PostgreSQL can't store a larger number.
Number = Annotated[int, Field(ge=0, le=2**63 - 1)]


class NewMessage(BaseModel):
    text: MessageText
    # A new random ID for each message. Use the same one when sending it again.
    client_id: UUID


class EditMessage(BaseModel):
    text: MessageText


class MarkRead(BaseModel):
    """The newest message the person has seen."""

    message_id: Number


class MessageOut(BaseModel):
    id: int
    kind: str
    # Empty for notices.
    sender_id: UUID | None
    sender_name: str | None
    text: str | None
    linked_id: UUID | None
    data: dict
    # A plain sentence for apps that don't know this kind, and for the group list.
    sentence: str
    client_id: UUID | None
    change_number: int
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None


class MessagePage(BaseModel):
    """Messages from oldest to newest."""

    messages: list[MessageOut]
    # There are older messages before these.
    has_more: bool
    # Send this as `since` when asking for changes later.
    change_number: int


class Changes(BaseModel):
    """New and changed messages, in the order it happened. Replace any the app already has."""

    messages: list[MessageOut]
    # Ask again with the new `change_number` to get the rest.
    has_more: bool
    change_number: int


class ChatSummary(BaseModel):
    """What the group list shows for one chat."""

    last_message: MessageOut | None = None
    # Stops at 100, so the app can show "99+".
    unread: int = 0
