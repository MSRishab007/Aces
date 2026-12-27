"""Finds a message and checks that the person is in its group."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException

from app.accounts.signed_in import CurrentUser
from app.chat.models import Message
from app.chat.schemas import Number
from app.database import Database
from app.groups.access import Access, in_group


@dataclass
class MessageAccess:
    message: Message
    access: Access


def in_message(message_id: Number, user: CurrentUser, db: Database) -> MessageAccess:
    message = db.get(Message, message_id)
    if message:
        try:
            return MessageAccess(message, in_group(message.group_id, user, db))
        except HTTPException:
            pass
    # The same answer whether it is missing or in someone else's group.
    raise HTTPException(404, "Message not found")


InMessage = Annotated[MessageAccess, Depends(in_message)]
