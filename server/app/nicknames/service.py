"""The rules for nicknames.

Everything else in Aces keeps using real names, and sends people's IDs along with them.
The app has the owner's list of nicknames and swaps the names when it shows them. This way
a nickname can never reach anyone else, and live messages can be the same for everybody.
"""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.groups.models import Group, Membership
from app.nicknames.models import Nickname
from app.nicknames.schemas import NicknameOut


def list_nicknames(db: Session, user: User) -> list[NicknameOut]:
    rows = db.scalars(select(Nickname).where(Nickname.owner_id == user.id))
    return [NicknameOut(user_id=row.person_id, nickname=row.nickname) for row in rows]


def set_nickname(db: Session, user: User, person_id: UUID, nickname: str) -> NicknameOut:
    if person_id == user.id:
        raise HTTPException(400, "To change your own name, edit your profile")
    if not _knows(db, user, person_id):
        # The same answer whether the person is a stranger or doesn't exist.
        raise HTTPException(404, "Person not found")
    add = insert(Nickname).values(owner_id=user.id, person_id=person_id, nickname=nickname)
    db.execute(
        add.on_conflict_do_update(
            index_elements=[Nickname.owner_id, Nickname.person_id], set_={"nickname": nickname}
        )
    )
    db.commit()
    return NicknameOut(user_id=person_id, nickname=nickname)


def remove_nickname(db: Session, user: User, person_id: UUID) -> None:
    db.execute(
        delete(Nickname).where(Nickname.owner_id == user.id, Nickname.person_id == person_id)
    )
    db.commit()


def _knows(db: Session, user: User, person_id: UUID) -> bool:
    """Whether the person is, or was, in a group that this user is in now.

    People who left still count, because their old messages are still there.
    """
    mine, theirs = aliased(Membership), aliased(Membership)
    return db.scalar(
        select(
            exists()
            .where(mine.user_id == user.id, mine.left_at.is_(None))
            .where(theirs.group_id == mine.group_id, theirs.user_id == person_id)
            .where(Group.id == mine.group_id, Group.deleted_at.is_(None))
        )
    )
