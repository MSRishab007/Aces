"""The API addresses for groups."""

from uuid import UUID

from fastapi import APIRouter

from app.accounts.signed_in import CurrentUser
from app.database import Database
from app.groups import service
from app.groups.access import AsAdmin, InGroup
from app.groups.schemas import (
    ChangeGroup,
    DeletedGroup,
    GroupDetails,
    GroupInList,
    Module,
    NewGroup,
    SwitchModule,
)

router = APIRouter(prefix="/groups", tags=["Groups"])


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
