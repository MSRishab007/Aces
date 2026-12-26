"""What the app sends for groups, and what it gets back."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel

from app.accounts.schemas import Name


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
