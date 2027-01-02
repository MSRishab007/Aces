"""Tags such as #GoaTrip. Each group has its own."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.chat.models import Message, MessageTag, Tag
from app.chat.schemas import TagOut
from app.chat.words import check_tags, tag_key
from app.groups.access import Access


def save_tags(db: Session, message: Message, names: list[str]) -> None:
    """Gives a message exactly these tags, creating any that are new to the group."""
    db.execute(delete(MessageTag).where(MessageTag.message_id == message.id))
    tags = use_tags(db, message.group_id, names)
    db.add_all(MessageTag(tag_id=tag.id, message_id=message.id) for tag in tags)
    db.flush()


def use_tags(db: Session, group_id: UUID, names: list[str]) -> list[Tag]:
    """Finds the group's tags with these names, creating any that are new.

    The names come back as the group first wrote them: GoaTrip, even for #goatrip.
    """
    wanted = {tag_key(name): name for name in reversed(check_tags(names))}
    if not wanted:
        return []
    # Always in the same order, so two people adding the same new tags can't block each other.
    rows = [{"group_id": group_id, "name": wanted[k], "key": k} for k in sorted(wanted)]
    db.execute(insert(Tag).values(rows).on_conflict_do_nothing())
    find = select(Tag).where(Tag.group_id == group_id, Tag.key.in_(wanted)).order_by(Tag.key)
    return list(db.scalars(find))


def list_tags(db: Session, access: Access) -> list[TagOut]:
    """The group's tags, most recently used first. Tags no longer on anything are left out."""
    rows = db.execute(
        select(Tag.name, func.count().label("count"))
        .join(MessageTag, MessageTag.tag_id == Tag.id)
        .where(Tag.group_id == access.group.id)
        .group_by(Tag.id)
        .order_by(func.max(MessageTag.message_id).desc())
    )
    return [TagOut(name=row.name, count=row.count) for row in rows]


def find_tag(db: Session, group_id: UUID, name: str) -> Tag:
    tag = db.scalar(select(Tag).where(Tag.group_id == group_id, Tag.key == tag_key(name)))
    if not tag:
        raise HTTPException(404, "Tag not found")
    return tag
