"""Decides who may use a group. Every address with a `group_id` uses one of these.

    access: InGroup    any member of the group
    access: AsAdmin    only an admin of the group
"""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy import select

from app.accounts.models import User
from app.accounts.signed_in import CurrentUser
from app.database import Database
from app.groups.models import ADMIN, Group, Membership


@dataclass
class Access:
    group: Group
    membership: Membership
    user: User


def in_group(group_id: UUID, user: CurrentUser, db: Database) -> Access:
    found = db.execute(
        select(Group, Membership)
        .join(Membership, Membership.group_id == Group.id)
        .where(
            Group.id == group_id,
            Group.deleted_at.is_(None),
            Membership.user_id == user.id,
            Membership.left_at.is_(None),
        )
    ).first()
    if not found:
        # The same answer whether the group is missing, deleted or simply not theirs,
        # so nobody can find out which groups exist.
        raise HTTPException(404, "Group not found")
    return Access(group=found.Group, membership=found.Membership, user=user)


InGroup = Annotated[Access, Depends(in_group)]


def as_admin(access: InGroup) -> Access:
    if access.membership.role != ADMIN:
        raise HTTPException(403, "Only an admin can do this")
    return access


AsAdmin = Annotated[Access, Depends(as_admin)]
