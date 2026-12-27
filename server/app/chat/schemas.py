"""What the app sends for chat, and what it gets back."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated
import unicodedata
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from app.chat.words import check_tags, one_emoji, tags_in


def _printable(text: str) -> str:
    if any(unicodedata.category(letter) == "Cc" and letter not in "\n\t" for letter in text):
        raise ValueError("Remove the special characters")
    return text


def _few_tags(text: str) -> str:
    check_tags(tags_in(text))
    return text


MessageText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
    AfterValidator(_printable),
    AfterValidator(_few_tags),
]
Emoji = Annotated[str, Field(max_length=40), AfterValidator(one_emoji)]
# PostgreSQL can't store a larger number.
Number = Annotated[int, Field(ge=0, le=2**63 - 1)]


class NewMessage(BaseModel):
    # Mentions are written as <@user ID> or <@everyone>, and tags as #GoaTrip.
    text: MessageText
    reply_to_id: Number | None = None
    # A new random ID for each message. Use the same one when sending it again.
    client_id: UUID


class EditMessage(BaseModel):
    text: MessageText


class MarkRead(BaseModel):
    """The newest message the person has seen."""

    message_id: Number


class Seen(BaseModel):
    """Which messages someone has seen: those after `after_id`, up to `up_to_id`."""

    user_id: UUID
    after_id: int
    up_to_id: int


class Notifications(StrEnum):
    """When a person wants to be notified. Replies to them count as mentions."""

    ALL = "all"
    MENTIONS = "mentions"
    NONE = "none"


class ChooseNotifications(BaseModel):
    notifications: Notifications


class Person(BaseModel):
    user_id: UUID
    name: str


class RepliedTo(BaseModel):
    """The start of the message being answered.

    If the app later gets a change to that message, it should also update this copy.
    """

    id: int
    sender_id: UUID | None
    sender_name: str | None
    sentence: str


class ReactionOut(BaseModel):
    emoji: str
    people: list[Person]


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
    reply_to: RepliedTo | None
    # The names behind each <@user ID> in the text.
    mentions: list[Person]
    tags: list[str]
    reactions: list[ReactionOut]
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
    # How many of those mention you or reply to you.
    unread_mentions: int = 0
    notifications: str = Notifications.ALL


class TagOut(BaseModel):
    name: str
    count: int


class TaggedMessages(BaseModel):
    """Messages with one tag, from oldest to newest."""

    messages: list[MessageOut]
    has_more: bool
