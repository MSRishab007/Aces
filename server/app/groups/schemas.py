"""What the app sends for groups, and what it gets back."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel

from app.accounts.schemas import Name
from app.chat.schemas import MessageOut


class Module(StrEnum):
    """Features an admin can switch on or off. Add new ones here, such as polls."""

    PHOTOS = "photos"
    MONEY = "money"


class NewGroup(BaseModel):
    name: Name
    # The app shows these already ticked. An empty list makes a group with only chat.
    modules: list[Module] = [Module.PHOTOS, Module.MONEY]


class ChangeGroup(BaseModel):
    name: Name


class SwitchModule(BaseModel):
    on: bool


class GroupInList(BaseModel):
    id: UUID
    name: str
    modules: list[str]
    my_role: str
    member_count: int
    last_message: MessageOut | None
    # Stops at 100, so the app can show "99+".
    unread: int
    # How many of those mention you or reply to you.
    unread_mentions: int
    notifications: str


class Member(BaseModel):
    user_id: UUID
    name: str
    role: str
    joined_at: datetime


class GroupDetails(BaseModel):
    id: UUID
    name: str
    modules: list[str]
    my_role: str
    created_at: datetime
    members: list[Member]


class DeletedGroup(BaseModel):
    id: UUID
    name: str
    deleted_at: datetime
    # After this, the group can't be restored.
    restore_before: datetime


class Role(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class ChangeRole(BaseModel):
    role: Role


class InviteLink(BaseModel):
    """The app turns `code` into a link to share."""

    id: UUID
    code: str
    created_by: str
    created_at: datetime
    expires_at: datetime


class InvitePreview(BaseModel):
    group_name: str
    member_count: int
    # Filled in only if this person is already in the group, so the app can open it.
    group_id: UUID | None


class RemovedPerson(BaseModel):
    user_id: UUID
    name: str
    removed_at: datetime
    removed_by: str
