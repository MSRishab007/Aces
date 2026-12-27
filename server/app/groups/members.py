"""The rules for invite links and for the people in a group.

Every change here first locks the group, so changes to one group happen one at a time.
Without that, two admins leaving at the same moment could leave a group with none.
"""

from datetime import UTC, datetime, timedelta
import secrets
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.chat import service as chat
from app.groups.access import Access
from app.groups.models import ADMIN, MEMBER, Group, Invite, Membership
from app.groups.schemas import GroupDetails, InviteLink, InvitePreview, RemovedPerson
from app.groups.service import group_details, lock
from app.live import news as live

INVITE_LASTS = timedelta(days=7)
MOST_PEOPLE = 50

# Letters and digits that are hard to confuse: no 0, O, 1, l or I.
CODE_LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
CODE_LENGTH = 12


# ---------- invite links ----------


def new_code() -> str:
    """A random code such as mK7pXw3RtQ9b.

    With 57 possible letters in each of 12 places, there are about 10^21 codes.
    `secrets` is made for this. The `random` module must not be used, as it can be predicted.
    """
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))


def create_invite(db: Session, access: Access) -> InviteLink:
    now = datetime.now(UTC)
    while True:
        invite = Invite(
            group_id=access.group.id,
            code=new_code(),
            created_by=access.user.id,
            created_at=now,
            expires_at=now + INVITE_LASTS,
        )
        try:
            with db.begin_nested():
                db.add(invite)
            break
        except IntegrityError as error:
            # PostgreSQL never accepts the same code twice. If that ever happens, try another one.
            if error.orig.diag.constraint_name != "uq_invites_code":
                raise
    db.commit()
    return _invite_link(invite, access.user.name)


def list_invites(db: Session, access: Access) -> list[InviteLink]:
    """Links that still work, newest first."""
    rows = db.execute(
        select(Invite, User.name)
        .join(User, User.id == Invite.created_by)
        .where(Invite.group_id == access.group.id, *_still_works())
        .order_by(Invite.created_at.desc())
    )
    return [_invite_link(invite, name) for invite, name in rows]


def cancel_invite(db: Session, access: Access, invite_id: UUID) -> None:
    invite = db.scalar(
        select(Invite).where(
            # Checking the group stops an admin cancelling another group's link.
            Invite.id == invite_id, Invite.group_id == access.group.id, *_still_works()
        )
    )
    if not invite:
        raise HTTPException(404, "Invite not found")
    invite.cancelled_at = datetime.now(UTC)
    db.commit()


def preview_invite(db: Session, user: User, code: str) -> InvitePreview:
    """Shows only what someone needs to decide. Members and messages stay hidden."""
    group = _group_for(db, code)
    mine = db.get(Membership, (group.id, user.id))
    already = mine is not None and mine.left_at is None
    return InvitePreview(
        group_name=group.name,
        member_count=_count_people(db, group),
        group_id=group.id if already else None,
    )


def join_group(db: Session, user: User, code: str) -> GroupDetails:
    group = _group_for(db, code)
    lock(db, group)
    # Look again, as the link may have been cancelled while waiting for the lock.
    _group_for(db, code)

    mine = db.get(Membership, (group.id, user.id), populate_existing=True)
    if mine and mine.left_at is None:
        db.rollback()  # already in the group, so there is nothing to change
        return group_details(db, Access(group, mine, user))
    if mine and mine.removed_by:
        raise HTTPException(403, "An admin removed you from this group. Ask an admin to allow you back")
    if _count_people(db, group) >= MOST_PEOPLE:
        raise HTTPException(409, f"This group is full. It can have up to {MOST_PEOPLE} people")

    if mine:
        # Coming back to the same row brings their history back too.
        mine.left_at = None
        mine.joined_at = datetime.now(UTC)
    else:
        mine = Membership(
            group_id=group.id, user_id=user.id, role=MEMBER, joined_at=datetime.now(UTC)
        )
        db.add(mine)
    db.flush()
    chat.post_notice(db, group.id, "joined", user_id=user.id)
    chat.start_reading(db, group.id, user.id)
    live.group_changed(db, group.id)
    db.commit()
    return group_details(db, Access(group, mine, user))


# ---------- people in the group ----------


def leave_group(db: Session, access: Access) -> None:
    _lock(db, access)
    if access.membership.role == ADMIN and _count_people(db, access.group, ADMIN) == 1:
        if _count_people(db, access.group) == 1:
            raise HTTPException(409, "You are the only person here. Delete the group instead")
        raise HTTPException(409, "Choose another admin before you leave")
    _end(access.membership)
    chat.post_notice(db, access.group.id, "left", user_id=access.user.id)
    live.group_changed(db, access.group.id, also=access.user.id)
    db.commit()


def change_role(db: Session, access: Access, user_id: UUID, role: str) -> GroupDetails:
    _lock(db, access, admin=True)
    member = _find_member(db, access.group, user_id)
    last_admin = member.role == ADMIN and _count_people(db, access.group, ADMIN) == 1
    if role == MEMBER and last_admin:
        raise HTTPException(409, "A group needs at least one admin. Choose another one first")
    member.role = role
    live.group_changed(db, access.group.id)
    db.commit()
    return group_details(db, access)


def remove_member(db: Session, access: Access, user_id: UUID) -> None:
    if user_id == access.user.id:
        raise HTTPException(400, "To go yourself, leave the group instead")
    _lock(db, access, admin=True)
    member = _find_member(db, access.group, user_id)
    _end(member)
    member.removed_by = access.user.id
    chat.post_notice(db, access.group.id, "removed", by=access.user.id, user_id=user_id)
    live.group_changed(db, access.group.id, also=user_id)
    db.commit()


def list_removed(db: Session, access: Access) -> list[RemovedPerson]:
    """People who can't return until an admin allows it, most recent first."""
    admin = aliased(User)
    rows = db.execute(
        select(Membership, User.name, admin.name.label("admin_name"))
        .join(User, User.id == Membership.user_id)
        .join(admin, admin.id == Membership.removed_by)
        .where(Membership.group_id == access.group.id)
        .order_by(Membership.left_at.desc())
    )
    return [
        RemovedPerson(user_id=m.user_id, name=name, removed_at=m.left_at, removed_by=admin_name)
        for m, name, admin_name in rows
    ]


def allow_back(db: Session, access: Access, user_id: UUID) -> None:
    """Lets a removed person use an invite link again. It doesn't add them to the group."""
    _lock(db, access, admin=True)
    member = db.get(Membership, (access.group.id, user_id), populate_existing=True)
    if not member or not member.removed_by:
        raise HTTPException(404, "Person not found")
    member.removed_by = None
    db.commit()


# ---------- helpers ----------


def _lock(db: Session, access: Access, admin: bool = False) -> None:
    """Waits for other changes to this group, then checks that this person may still go on."""
    lock(db, access.group)
    db.refresh(access.membership)
    if access.group.deleted_at or access.membership.left_at:
        raise HTTPException(404, "Group not found")
    if admin and access.membership.role != ADMIN:
        raise HTTPException(403, "Only an admin can do this")


def _find_member(db: Session, group: Group, user_id: UUID) -> Membership:
    member = db.get(Membership, (group.id, user_id), populate_existing=True)
    if not member or member.left_at:
        raise HTTPException(404, "Person not found")
    return member


def _end(membership: Membership) -> None:
    membership.role = MEMBER
    membership.left_at = datetime.now(UTC)


def _count_people(db: Session, group: Group, role: str | None = None) -> int:
    count = (
        select(func.count())
        .select_from(Membership)
        .where(Membership.group_id == group.id, Membership.left_at.is_(None))
    )
    return db.scalar(count.where(Membership.role == role) if role else count)


def _still_works() -> tuple:
    return (Invite.cancelled_at.is_(None), Invite.expires_at > datetime.now(UTC))


def _group_for(db: Session, code: str) -> Group:
    """The group a link leads to. A wrong, old or cancelled link gives the same answer."""
    group = db.scalar(
        select(Group)
        .join(Invite, Invite.group_id == Group.id)
        .where(Invite.code == code, Group.deleted_at.is_(None), *_still_works())
    )
    if not group:
        raise HTTPException(404, "This invite link doesn't work. Ask for a new one")
    return group


def _invite_link(invite: Invite, created_by: str) -> InviteLink:
    return InviteLink(
        id=invite.id,
        code=invite.code,
        created_by=created_by,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
    )
