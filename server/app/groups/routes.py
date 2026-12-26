"""The API addresses for groups."""

from uuid import UUID

from fastapi import APIRouter

from app.accounts.signed_in import CurrentUser
from app.database import Database
from app.groups import members, service
from app.groups.access import AsAdmin, InGroup
from app.groups.schemas import (
    ChangeGroup,
    ChangeRole,
    DeletedGroup,
    GroupDetails,
    GroupInList,
    InviteLink,
    InvitePreview,
    Module,
    NewGroup,
    RemovedPerson,
    SwitchModule,
)

router = APIRouter(prefix="/groups", tags=["Groups"])
# Used by people who are not in the group yet, so these have no group ID.
invites = APIRouter(prefix="/invites", tags=["Invites"])


@router.post("", status_code=201)
def create_group(details: NewGroup, user: CurrentUser, db: Database) -> GroupDetails:
    """Creates a group with the modules you choose. You become its first admin."""
    return service.create_group(db, user, details)


@router.get("")
def my_groups(user: CurrentUser, db: Database) -> list[GroupInList]:
    return service.list_groups(db, user)


# This must stay above "/{group_id}", or "deleted" would be read as a group's ID.
@router.get("/deleted")
def deleted_groups(user: CurrentUser, db: Database) -> list[DeletedGroup]:
    """Groups you deleted, or another admin did, that you can still restore."""
    return service.list_deleted(db, user)


@router.get("/{group_id}")
def open_group(access: InGroup, db: Database) -> GroupDetails:
    return service.group_details(db, access)


@router.patch("/{group_id}")
def change_group(details: ChangeGroup, access: InGroup, db: Database) -> GroupDetails:
    """Any member can rename the group."""
    return service.rename_group(db, access, details.name)


@router.put("/{group_id}/modules/{module}")
def switch_module(module: Module, details: SwitchModule, access: AsAdmin, db: Database) -> GroupDetails:
    """Switches a feature on or off. Nothing is deleted when it is off."""
    return service.switch_module(db, access, module, details.on)


@router.delete("/{group_id}", status_code=204)
def delete_group(access: AsAdmin, db: Database) -> None:
    """Hides the group from everyone. An admin can restore it within 30 days."""
    service.delete_group(db, access)


@router.post("/{group_id}/restore")
def restore_group(group_id: UUID, user: CurrentUser, db: Database) -> GroupDetails:
    return service.restore_group(db, user, group_id)


# ---------- people in the group ----------


@router.post("/{group_id}/leave", status_code=204)
def leave_group(access: InGroup, db: Database) -> None:
    members.leave_group(db, access)


@router.patch("/{group_id}/members/{user_id}")
def change_role(user_id: UUID, details: ChangeRole, access: AsAdmin, db: Database) -> GroupDetails:
    """Makes someone an admin, or an ordinary member again."""
    return members.change_role(db, access, user_id, details.role)


@router.delete("/{group_id}/members/{user_id}", status_code=204)
def remove_member(user_id: UUID, access: AsAdmin, db: Database) -> None:
    """Removes someone. They can't return until an admin allows it."""
    members.remove_member(db, access, user_id)


@router.get("/{group_id}/removed")
def removed_people(access: AsAdmin, db: Database) -> list[RemovedPerson]:
    return members.list_removed(db, access)


@router.delete("/{group_id}/removed/{user_id}", status_code=204)
def allow_back(user_id: UUID, access: AsAdmin, db: Database) -> None:
    """Lets a removed person use an invite link again. It doesn't add them to the group."""
    members.allow_back(db, access, user_id)


# ---------- invite links ----------


@router.post("/{group_id}/invites", status_code=201)
def create_invite(access: AsAdmin, db: Database) -> InviteLink:
    """Creates a link that works for 7 days. Anyone who has it can join."""
    return members.create_invite(db, access)


@router.get("/{group_id}/invites")
def active_invites(access: AsAdmin, db: Database) -> list[InviteLink]:
    return members.list_invites(db, access)


@router.delete("/{group_id}/invites/{invite_id}", status_code=204)
def cancel_invite(invite_id: UUID, access: AsAdmin, db: Database) -> None:
    members.cancel_invite(db, access, invite_id)


@invites.get("/{code}")
def preview_invite(code: str, user: CurrentUser, db: Database) -> InvitePreview:
    """What to show before someone joins: only the group's name and size."""
    return members.preview_invite(db, user, code)


@invites.post("/{code}/join")
def join_group(code: str, user: CurrentUser, db: Database) -> GroupDetails:
    return members.join_group(db, user, code)
