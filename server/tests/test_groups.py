from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.groups.models import Group, Membership


@pytest.fixture
def rahul(person):
    return person("Rahul")


@pytest.fixture
def aman(person):
    return person("Aman")


@pytest.fixture
def group(rahul):
    """Rahul's group. Its address is /groups/<id>."""
    return "/groups/" + rahul.call("POST", "/groups", name="Friends").json()["id"]


@pytest.fixture
def join(db):
    """Puts someone in a group directly, until invites exist."""

    def go(group, who, role="member"):
        db.add(Membership(group_id=group.split("/")[-1], user_id=who.id, role=role))
        db.commit()

    return go


# ---------- creating and opening ----------


def test_create_a_group(rahul):
    reply = rahul.call("POST", "/groups", name="  Goa Gang ")
    assert reply.status_code == 201
    body = reply.json()
    assert body["name"] == "Goa Gang"
    assert body["modules"] == ["photos", "money"]
    assert body["my_role"] == "admin"
    assert [(m["user_id"], m["name"], m["role"]) for m in body["members"]] == [(rahul.id, "Rahul", "admin")]
    assert rahul.call("GET", f"/groups/{body['id']}").json() == body


@pytest.mark.parametrize(
    ("chosen", "result"),
    [
        (["photos"], ["photos"]),
        (["money", "photos", "money"], ["photos", "money"]),
        ([], []),
    ],
)
def test_choose_modules_while_creating(rahul, chosen, result):
    reply = rahul.call("POST", "/groups", name="Friends", modules=chosen)
    assert reply.status_code == 201
    assert reply.json()["modules"] == result
    assert rahul.call("GET", "/groups").json()[0]["modules"] == result


def test_cannot_choose_an_unknown_module(rahul):
    assert rahul.call("POST", "/groups", name="Friends", modules=["zomato"]).status_code == 422
    assert rahul.call("GET", "/groups").json() == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 51])
def test_group_needs_a_sensible_name(rahul, name):
    assert rahul.call("POST", "/groups", name=name).status_code == 422


def test_list_shows_only_my_groups(rahul, aman, group, join):
    aman.call("POST", "/groups", name="Family")
    join(group, aman)
    assert [(g["name"], g["my_role"], g["member_count"]) for g in rahul.call("GET", "/groups").json()] == [
        ("Friends", "admin", 2)
    ]
    assert {(g["name"], g["my_role"], g["member_count"]) for g in aman.call("GET", "/groups").json()} == {
        ("Friends", "member", 2),
        ("Family", "admin", 1),
    }


# ---------- who may do what ----------

EVERY_ACTION = [
    ("GET", "", {}),
    ("PATCH", "", {"name": "New"}),
    ("PUT", "/modules/money", {"on": False}),
    ("DELETE", "", {}),
    ("POST", "/restore", {}),
]


@pytest.mark.parametrize(("method", "action", "body"), EVERY_ACTION)
def test_outsiders_cannot_tell_that_a_group_exists(aman, group, method, action, body):
    real = aman.call(method, group + action, **body)
    missing = aman.call(method, "/groups/00000000-0000-4000-8000-000000000000" + action, **body)
    assert real.status_code == missing.status_code == 404
    assert real.json() == missing.json() == {"detail": "Group not found"}


@pytest.mark.parametrize(("method", "action", "body"), EVERY_ACTION)
def test_people_who_left_are_outsiders(aman, group, join, db, method, action, body):
    join(group, aman)
    db.execute(update(Membership).where(Membership.user_id == aman.id).values(left_at=datetime.now(UTC)))
    db.commit()
    assert aman.call(method, group + action, **body).status_code == 404
    assert aman.call("GET", "/groups").json() == []


def test_members_can_rename_but_not_run_the_group(rahul, aman, group, join):
    join(group, aman)
    assert aman.call("PATCH", group, name="Best Friends").status_code == 200
    assert rahul.call("GET", group).json()["name"] == "Best Friends"
    for method, action, body in (("PUT", "/modules/money", {"on": False}), ("DELETE", "", {})):
        reply = aman.call(method, group + action, **body)
        assert reply.status_code == 403
        assert reply.json() == {"detail": "Only an admin can do this"}


def test_must_be_signed_in(client):
    assert client.get("/v1/groups").status_code == 401
    assert client.post("/v1/groups", json={"name": "Friends"}).status_code == 401


# ---------- modules ----------


def test_switch_modules(rahul, group):
    assert rahul.call("PUT", group + "/modules/money", on=False).json()["modules"] == ["photos"]
    assert rahul.call("PUT", group + "/modules/money", on=False).json()["modules"] == ["photos"]
    rahul.call("PUT", group + "/modules/money", on=True)
    assert rahul.call("PUT", group + "/modules/money", on=True).json()["modules"] == ["photos", "money"]
    rahul.call("PUT", group + "/modules/photos", on=False)
    assert rahul.call("PUT", group + "/modules/photos", on=True).json()["modules"] == ["photos", "money"]
    rahul.call("PUT", group + "/modules/money", on=False)
    assert rahul.call("PUT", group + "/modules/photos", on=False).json()["modules"] == []


def test_unknown_module(rahul, group):
    assert rahul.call("PUT", group + "/modules/zomato", on=True).status_code == 422


# ---------- deleting and restoring ----------


def test_delete_and_restore(rahul, aman, group, join):
    join(group, aman)
    before = rahul.call("GET", group).json()
    assert rahul.call("DELETE", group).status_code == 204
    for someone in (rahul, aman):
        assert someone.call("GET", group).status_code == 404
        assert someone.call("GET", "/groups").json() == []

    [deleted] = rahul.call("GET", "/groups/deleted").json()
    assert deleted["name"] == "Friends"
    days = datetime.fromisoformat(deleted["restore_before"]) - datetime.fromisoformat(deleted["deleted_at"])
    assert days == timedelta(days=30)

    # Members who aren't admins can neither see nor restore it.
    assert aman.call("GET", "/groups/deleted").json() == []
    assert aman.call("POST", group + "/restore").status_code == 404

    assert rahul.call("POST", group + "/restore").json() == before
    assert aman.call("GET", group).status_code == 200
    assert rahul.call("GET", "/groups/deleted").json() == []


def test_cannot_restore_after_thirty_days(rahul, group, db):
    rahul.call("DELETE", group)
    db.execute(update(Group).values(deleted_at=Group.deleted_at - timedelta(days=30)))
    db.commit()
    assert rahul.call("GET", "/groups/deleted").json() == []
    assert rahul.call("POST", group + "/restore").status_code == 404


def test_a_group_that_was_not_deleted_cannot_be_restored(rahul, group):
    assert rahul.call("POST", group + "/restore").status_code == 404


# ---------- rules in the database itself ----------


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"role": "owner"}, "ck_memberships_role"),
        ({"left_at": datetime.now(UTC)}, "ck_memberships_admins_have_not_left"),
        ({"removed_by": "self"}, "ck_memberships_removed_people_have_left"),
    ],
)
def test_impossible_memberships_are_refused(rahul, group, db, changes, rule):
    if changes.get("removed_by"):
        changes = {"removed_by": rahul.id}
    with pytest.raises(IntegrityError) as error:
        db.execute(update(Membership).values(**changes))
    assert error.value.orig.diag.constraint_name == rule


def test_one_row_for_each_person_in_a_group(rahul, group, join, db):
    with pytest.raises(IntegrityError):
        join(group, rahul)
    db.rollback()
    assert len(db.scalars(select(Membership)).all()) == 1
