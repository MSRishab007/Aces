from datetime import timedelta

import pytest
from sqlalchemy import insert, update

from app.accounts.models import User
from app.groups import members
from app.groups.models import Invite, Membership

DEAD_LINK = {"detail": "This invite link doesn't work. Ask for a new one"}


@pytest.fixture
def rahul(person):
    return person("Rahul")


@pytest.fixture
def aman(person):
    return person("Aman")


@pytest.fixture
def priya(person):
    return person("Priya")


@pytest.fixture
def group(rahul):
    return "/groups/" + rahul.call("POST", "/groups", name="Friends").json()["id"]


@pytest.fixture
def link(rahul, group):
    """The address of an invite made by Rahul."""
    return "/invites/" + rahul.call("POST", group + "/invites").json()["code"]


def join(link, *people):
    for someone in people:
        assert someone.call("POST", link + "/join").status_code == 200


def roles(someone, group):
    return {m["name"]: m["role"] for m in someone.call("GET", group).json()["members"]}


# ---------- invite links ----------


def test_codes_are_random_and_easy_to_read():
    codes = {members.new_code() for _ in range(2000)}
    assert len(codes) == 2000
    assert all(len(c) == 12 and c.isalnum() and not set(c) & set("0O1lI") for c in codes)


def test_a_repeated_code_is_replaced(rahul, aman, group, link, monkeypatch):
    used = link.split("/")[-1]
    codes = iter([used, used, "aNewCode2345"])
    monkeypatch.setattr(members, "new_code", lambda: next(codes))
    other = "/groups/" + aman.call("POST", "/groups", name="Other").json()["id"]
    reply = aman.call("POST", other + "/invites")
    assert reply.status_code == 201
    assert reply.json()["code"] == "aNewCode2345"
    assert aman.call("GET", link).json()["group_name"] == "Friends"  # the first link is untouched


def test_preview_then_join(rahul, aman, group, link):
    preview = aman.call("GET", link).json()
    assert preview == {"group_name": "Friends", "member_count": 1, "group_id": None}
    assert aman.call("GET", group).status_code == 404  # looking is not joining

    reply = aman.call("POST", link + "/join")
    assert reply.status_code == 200
    assert reply.json()["my_role"] == "member"
    assert roles(rahul, group) == {"Rahul": "admin", "Aman": "member"}
    assert aman.call("GET", link).json()["group_id"] == group.split("/")[-1]


def test_one_link_works_for_many_people_and_joining_twice_is_harmless(rahul, aman, priya, group, link):
    join(link, aman, priya, aman)
    join(link, rahul)
    assert roles(rahul, group) == {"Rahul": "admin", "Aman": "member", "Priya": "member"}


def test_list_and_cancel(rahul, aman, group, link):
    [invite] = rahul.call("GET", group + "/invites").json()
    assert invite["created_by"] == "Rahul"
    assert link.endswith(invite["code"])
    cancel = f"{group}/invites/{invite['id']}"
    assert rahul.call("DELETE", cancel).status_code == 204
    assert rahul.call("DELETE", cancel).status_code == 404
    assert rahul.call("GET", group + "/invites").json() == []
    assert aman.call("POST", link + "/join").json() == DEAD_LINK


def test_link_stops_after_seven_days(rahul, aman, group, link, db):
    db.execute(update(Invite).values(expires_at=Invite.expires_at - timedelta(days=7)))
    db.commit()
    assert aman.call("GET", link).json() == DEAD_LINK
    assert aman.call("POST", link + "/join").json() == DEAD_LINK
    assert rahul.call("GET", group + "/invites").json() == []


def test_unknown_link_and_deleted_group_look_the_same(rahul, aman, group, link):
    unknown = aman.call("GET", "/invites/nothing")
    rahul.call("DELETE", group)
    deleted = aman.call("GET", link)
    assert unknown.status_code == deleted.status_code == 404
    assert unknown.json() == deleted.json() == DEAD_LINK


def test_cannot_cancel_another_groups_invite(rahul, aman, group, link):
    other = "/groups/" + aman.call("POST", "/groups", name="Other").json()["id"]
    [invite] = rahul.call("GET", group + "/invites").json()
    assert aman.call("DELETE", f"{other}/invites/{invite['id']}").status_code == 404
    assert aman.call("GET", link).status_code == 200


def test_group_is_full_at_fifty(rahul, aman, priya, group, link, db):
    ids = db.scalars(
        insert(User).returning(User.id),
        [{"name": "X", "email": f"x{i}@example.com", "password_hash": "x"} for i in range(48)],
    ).all()
    db.execute(
        insert(Membership),
        [{"group_id": group.split("/")[-1], "user_id": i, "role": "member"} for i in ids],
    )
    db.commit()
    join(link, aman)
    reply = priya.call("POST", link + "/join")
    assert reply.status_code == 409
    assert "full" in reply.json()["detail"]
    join(link, aman)  # people already inside are not affected
    aman.call("POST", group + "/leave")
    join(link, priya)


# ---------- leaving ----------


def test_leave_and_come_back(rahul, aman, group, link, db):
    join(link, aman)
    assert aman.call("POST", group + "/leave").status_code == 204
    assert aman.call("GET", group).status_code == 404
    assert roles(rahul, group) == {"Rahul": "admin"}
    assert rahul.call("GET", group + "/removed").json() == []
    join(link, aman)
    assert roles(aman, group) == {"Rahul": "admin", "Aman": "member"}


def test_last_admin_must_choose_another_first(rahul, aman, group, link):
    assert "Delete the group" in rahul.call("POST", group + "/leave").json()["detail"]
    join(link, aman)
    reply = rahul.call("POST", group + "/leave")
    assert reply.status_code == 409
    assert reply.json() == {"detail": "Choose another admin before you leave"}
    rahul.call("PATCH", f"{group}/members/{aman.id}", role="admin")
    assert rahul.call("POST", group + "/leave").status_code == 204
    assert roles(aman, group) == {"Aman": "admin"}


def test_an_admin_who_returns_is_an_ordinary_member(rahul, aman, group, link):
    join(link, aman)
    rahul.call("PATCH", f"{group}/members/{aman.id}", role="admin")
    aman.call("POST", group + "/leave")
    join(link, aman)
    assert roles(rahul, group)["Aman"] == "member"


# ---------- roles ----------


def test_change_roles(rahul, aman, group, link):
    join(link, aman)
    mine, his = f"{group}/members/{rahul.id}", f"{group}/members/{aman.id}"
    assert rahul.call("PATCH", mine, role="member").status_code == 409
    reply = rahul.call("PATCH", his, role="admin")
    assert {m["name"]: m["role"] for m in reply.json()["members"]} == {"Rahul": "admin", "Aman": "admin"}
    assert aman.call("PATCH", mine, role="member").status_code == 200
    assert rahul.call("PATCH", his, role="member").status_code == 403
    assert aman.call("PATCH", his, role="owner").status_code == 422


# ---------- removing ----------


def test_removed_person_needs_permission_to_return(rahul, aman, group, link):
    join(link, aman)
    assert rahul.call("DELETE", f"{group}/members/{aman.id}").status_code == 204
    assert aman.call("GET", group).status_code == 404
    assert aman.call("POST", link + "/join").status_code == 403

    [removed] = rahul.call("GET", group + "/removed").json()
    assert (removed["name"], removed["removed_by"]) == ("Aman", "Rahul")

    allow = f"{group}/removed/{aman.id}"
    assert rahul.call("DELETE", allow).status_code == 204
    assert roles(rahul, group) == {"Rahul": "admin"}  # allowed, but not added
    assert rahul.call("GET", group + "/removed").json() == []
    assert rahul.call("DELETE", allow).status_code == 404
    join(link, aman)


def test_cannot_remove_yourself_or_someone_who_is_not_there(rahul, aman, group):
    assert rahul.call("DELETE", f"{group}/members/{rahul.id}").status_code == 400
    assert rahul.call("DELETE", f"{group}/members/{aman.id}").status_code == 404


# ---------- who may do this ----------


def admin_actions(group, person):
    return [
        ("POST", f"{group}/invites", {}),
        ("GET", f"{group}/invites", {}),
        ("DELETE", f"{group}/invites/{person.id}", {}),
        ("PATCH", f"{group}/members/{person.id}", {"role": "admin"}),
        ("DELETE", f"{group}/members/{person.id}", {}),
        ("GET", f"{group}/removed", {}),
        ("DELETE", f"{group}/removed/{person.id}", {}),
    ]


def test_only_admins_manage_people(rahul, aman, priya, group, link):
    join(link, aman)
    for method, address, body in admin_actions(group, rahul):
        assert aman.call(method, address, **body).status_code == 403, address
        assert priya.call(method, address, **body).status_code == 404, address
    assert priya.call("POST", group + "/leave").status_code == 404


def test_links_need_a_signed_in_person(client, link):
    assert client.get("/v1" + link).status_code == 401
    assert client.post("/v1" + link + "/join").status_code == 401
