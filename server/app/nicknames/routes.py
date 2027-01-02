"""The API addresses for nicknames. Each person only ever reaches their own."""

from uuid import UUID

from fastapi import APIRouter

from app.accounts.signed_in import CurrentUser
from app.database import Database
from app.nicknames import service
from app.nicknames.schemas import NicknameOut, SetNickname

router = APIRouter(prefix="/me/nicknames", tags=["Nicknames"])


@router.get("")
def list_nicknames(user: CurrentUser, db: Database) -> list[NicknameOut]:
    """The names you gave others. The app shows these instead of their real names."""
    return service.list_nicknames(db, user)


@router.put("/{user_id}")
def set_nickname(
    user_id: UUID, details: SetNickname, user: CurrentUser, db: Database
) -> NicknameOut:
    """Name someone in one of your groups. Nobody else can see it, and they are not told."""
    return service.set_nickname(db, user, user_id, details.nickname)


@router.delete("/{user_id}", status_code=204)
def remove_nickname(user_id: UUID, user: CurrentUser, db: Database) -> None:
    """Goes back to their real name."""
    service.remove_nickname(db, user, user_id)
