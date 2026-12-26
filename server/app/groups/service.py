"""The rules for groups."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.groups.access import Access
from app.groups.models import ADMIN, Group, Membership
from app.groups.schemas import DeletedGroup, GroupDetails, GroupInList, Member, Module, NewGroup

CAN_RESTORE_FOR = timedelta(days=30)

_mine = aliased(Membership)


def create_group(db: Session, user: User, details: NewGroup) -> GroupDetails:
    """Creates a group with this person as its first admin."""
    group = Group(name=details.name, modules=_tidy(details.modules), created_by=user.id)
    db.add(group)
    db.flush()
    membership = Membership(group_id=group.id, user_id=user.id, role=ADMIN)
    db.add(membership)
    db.commit()
    return group_details(db, Access(group, membership, user))


def list_groups(db: Session, user: User) -> list[GroupInList]:
    """The person's groups, most recently joined first."""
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
    )
    return [
        GroupInList(
            id=row.Group.id,
            name=row.Group.name,
            modules=row.Group.modules,
            my_role=row.role,
            member_count=row.people,
        )
        for row in rows
    ]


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
    access.group.name = name
    db.commit()
    return group_details(db, access)


def switch_module(db: Session, access: Access, module: Module, on: bool) -> GroupDetails:
    """Switching a module off only hides it. Its data is kept."""
    # Wait for other changes to this group, so switching two modules at once keeps both.
    db.refresh(access.group, with_for_update=True)
    others = [m for m in access.group.modules if m != module]
    access.group.modules = _tidy([*others, module] if on else others)
    db.commit()
    return group_details(db, access)


def _tidy(modules: list[str]) -> list[str]:
    """No repeats, and always in the same order."""
    return [m for m in Module if m in modules]


def delete_group(db: Session, access: Access) -> None:
    access.group.deleted_at = datetime.now(UTC)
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
