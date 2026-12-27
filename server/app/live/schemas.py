"""What travels over a live connection. Everything is JSON with a `type`.

The app ignores any type it doesn't know, so new ones can be added later.
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.chat.schemas import MessageOut


# ---------- from the server ----------


class Ready(BaseModel):
    """Signed in. The app now asks /changes for whatever it missed."""

    type: Literal["ready"] = "ready"


class LiveMessages(BaseModel):
    """New and changed messages, in order.

    If the app's own change number is lower than `since`, it missed something and must
    ask /changes. Otherwise it saves these and moves on to `change_number`.
    """

    type: Literal["messages"] = "messages"
    group_id: UUID
    since: int
    change_number: int
    messages: list[MessageOut]


class LiveRead(BaseModel):
    """Someone has seen every message up to this one."""

    type: Literal["read"] = "read"
    group_id: UUID
    user_id: UUID
    message_id: int


class LiveTyping(BaseModel):
    """Show "typing…" for 5 seconds, or until a message from this person arrives."""

    type: Literal["typing"] = "typing"
    group_id: UUID
    user_id: UUID


class LiveGroup(BaseModel):
    """The group's name, modules or people changed. Load it again.

    If the answer is "Group not found", the person is no longer in it.
    """

    type: Literal["group"] = "group"
    group_id: UUID


# ---------- from the app ----------


class SignIn(BaseModel):
    """Always the first thing the app sends."""

    token: str


class Typing(BaseModel):
    """Sent when someone starts typing, and every few seconds while they go on."""

    type: Literal["typing"]
    group_id: UUID
