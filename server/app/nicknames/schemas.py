"""What the app sends for nicknames, and what it gets back."""

from uuid import UUID

from pydantic import BaseModel

from app.accounts.schemas import Name


class SetNickname(BaseModel):
    nickname: Name


class NicknameOut(BaseModel):
    user_id: UUID
    nickname: str
