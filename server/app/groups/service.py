"""The rules for groups."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.chat import service as chat
from app.groups.access import Access
from app.groups.models import ADMIN, Group, Membership
from app.groups.schemas import DeletedGroup, GroupDetails, GroupInList, Member, Module, NewGroup
from app.live import news as live

CAN_RESTORE_FOR = timedelta(days=30)

_mine = aliased(Membership)


def create_group(db: Session, user: User, details: NewGroup) -> GroupDetails:
    """Creates a group with this person as its first admin."""
    group = Group(name=details.name, modules=_tidy(details.modules), created_by=user.id)
    db.add(group)
    db.flush()
    membership = Membership(group_id=group.id, user_id=user.id, role=ADMIN)
    db.add(membership)
    db.flush()
    chat.post_notice(db, group.id, "created", by=user.id)
    chat.start_reading(db, group.id, user.id)
    live.group_changed(db, group.id)
    db.commit()
    return group_details(db, Access(group, membership, user))


def list_groups(db: Session, user: User) -> list[GroupInList]:
    """The person's groups, with the latest message first."""
    people = (
        select(func.count())
        .select_from(Membership)
        .where(Membership.group_id == Group.id, Membership.left_at.is_(None))
        .correlate(Group)
        .scalar_subquery()
    )
    # Select "mine" under another name, so it isn't confused with the people being counted.
    rows = db.execute(
        select(Group, _mine.role, people.label("people"))
        .join(_mine, _mine.group_id == Group.id)
        .where(_mine.user_id == user.id, _mine.left_at.is_(None), Group.deleted_at.is_(None))
        .order_by(_mine.joined_at.desc())
    ).all()
    chats = chat.summaries(db, user, [row.Group.id for row in rows])
    groups = [
        GroupInList(
            id=row.Group.id,
            name=row.Group.name,
            modules=row.Group.modules,
            my_role=row.role,
            member_count=row.people,
            last_message=chats[row.Group.id].last_message,
            unread=chats[row.Group.id].unread,
            unread_mentions=chats[row.Group.id].unread_mentions,
            notifications=chats[row.Group.id].notifications,
        )
        for row in rows
    ]
    return sorted(groups, key=lambda g: g.last_message.id if g.last_message else 0, reverse=True)


def group_details(db: Session, access: Access) -> GroupDetails:
    group = access.group
    members = db.execute(
        select(Membership, User.name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, Membership.left_at.is_(None))
        .order_by(Membership.joined_at, User.name)
    )
    return GroupDetails(
        id=group.id,
        name=group.name,
        modules=group.modules,
        my_role=access.membership.role,
        created_at=group.created_at,
        members=[
            Member(user_id=m.user_id, name=name, role=m.role, joined_at=m.joined_at)
            for m, name in members
        ],
    )


def rename_group(db: Session, access: Access, name: str) -> GroupDetails:
    if name != access.group.name:
        access.group.name = name
        db.flush()
        chat.post_notice(db, access.group.id, "renamed", by=access.user.id, name=name)
        live.group_changed(db, access.group.id)
        db.commit()
    return group_details(db, access)


def switch_module(db: Session, access: Access, module: Module, on: bool) -> GroupDetails:
    """Switching a module off only hides it. Its data is kept."""
    # Wait for other changes to this group, so switching two modules at once keeps both.
    lock(db, access.group)
    if on != (module in access.group.modules):
        others = [m for m in access.group.modules if m != module]
        access.group.modules = _tidy([*others, module] if on else others)
        db.flush()
        event = "module_on" if on else "module_off"
        chat.post_notice(db, access.group.id, event, by=access.user.id, module=module)
        live.group_changed(db, access.group.id)
    db.commit()
    return group_details(db, access)


def lock(db: Session, group: Group) -> None:
    """Makes other changes to this group wait, and reads the group again.

    `key_share` lets people keep sending messages meanwhile. A stricter lock could end up
    waiting for a new message while that message waits for the lock.
    """
    db.refresh(group, with_for_update={"key_share": True})


def lock_for(db: Session, access: Access, admin: bool = False) -> None:
    """Waits for other changes to this group, then checks that this person may still go on."""
    lock(db, access.group)
    db.refresh(access.membership)
    if access.group.deleted_at or access.membership.left_at:
        raise HTTPException(404, "Group not found")
    if admin and access.membership.role != ADMIN:
        raise HTTPException(403, "Only an admin can do this")


def _tidy(modules: list[str]) -> list[str]:
    """No repeats, and always in the same order."""
    return [m for m in Module if m in modules]


def delete_group(db: Session, access: Access) -> None:
    access.group.deleted_at = datetime.now(UTC)
    live.group_changed(db, access.group.id)
    db.commit()


def list_deleted(db: Session, user: User) -> list[DeletedGroup]:
    """Groups this person can still restore, most recently deleted first."""
    groups = db.scalars(_can_restore(user).order_by(Group.deleted_at.desc()))
    return [
        DeletedGroup(
            id=g.id, name=g.name, deleted_at=g.deleted_at, restore_before=g.deleted_at + CAN_RESTORE_FOR
        )
        for g in groups
    ]


def restore_group(db: Session, user: User, group_id: UUID) -> GroupDetails:
    group = db.scalar(_can_restore(user).where(Group.id == group_id))
    if not group:
        raise HTTPException(404, "Group not found")
    group.deleted_at = None
    live.group_changed(db, group.id)
    db.commit()
    membership = db.get_one(Membership, (group.id, user.id))
    return group_details(db, Access(group, membership, user))


def _can_restore(user: User):
    """Deleted groups where this person is an admin and the time limit has not passed."""
    return (
        select(Group)
        .join(Membership, Membership.group_id == Group.id)
        .where(
            Group.deleted_at > datetime.now(UTC) - CAN_RESTORE_FOR,
            Membership.user_id == user.id,
            Membership.role == ADMIN,
        )
    )
