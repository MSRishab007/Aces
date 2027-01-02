from uuid import uuid4

import pytest


def name_them(owner, person_id, nickname):
    return owner.call("PUT", f"/me/nicknames/{person_id}", nickname=nickname)


def names(owner):
    return {n["user_id"]: n["nickname"] for n in owner.call("GET", "/me/nicknames").json()}


def test_set_change_and_remove(rahul, aman, group):
    assert names(rahul) == {}
    reply = name_them(rahul, aman.id, "  Hostel Aman ")
    assert reply.json() == {"user_id": aman.id, "nickname": "Hostel Aman"}
    name_them(rahul, aman.id, "Roomie")
    assert names(rahul) == {aman.id: "Roomie"}
    for _ in range(2):  # removing it again is fine
        assert rahul.call("DELETE", f"/me/nicknames/{aman.id}").status_code == 204
    assert names(rahul) == {}


def test_nobody_else_ever_sees_it(rahul, aman, group, person):
    priya = person("Priya")
    code = rahul.call("POST", group + "/invites").json()["code"]
    priya.call("POST", f"/invites/{code}/join")
    name_them(rahul, aman.id, "Snorer")
    text = f"<@{aman.id}> hi"
    rahul.call("POST", group + "/messages", text=text, client_id=str(uuid4()))
    for someone in (aman, priya):
        assert names(someone) == {}
        for address in ("/me", "/groups", group, group + "/messages", "/me/nicknames"):
            assert "Snorer" not in someone.call("GET", address).text


def test_each_person_has_their_own(rahul, aman, group, person):
    priya = person("Priya")
    code = rahul.call("POST", group + "/invites").json()["code"]
    priya.call("POST", f"/invites/{code}/join")
    name_them(rahul, aman.id, "Roomie")
    name_them(priya, aman.id, "Bro")
    priya.call("DELETE", f"/me/nicknames/{rahul.id}")
    assert (names(rahul), names(priya)) == ({aman.id: "Roomie"}, {aman.id: "Bro"})
    priya.call("DELETE", f"/me/nicknames/{aman.id}")
    assert names(rahul) == {aman.id: "Roomie"}


def test_only_people_from_your_groups(rahul, group, person):
    priya = person("Priya")
    stranger, missing = name_them(rahul, priya.id, "X"), name_them(rahul, uuid4(), "X")
    assert stranger.status_code == missing.status_code == 404
    assert stranger.json() == missing.json()
    assert name_them(rahul, rahul.id, "X").status_code == 400


def test_people_who_left_can_still_be_named(rahul, aman, group):
    aman.call("POST", group + "/leave")
    assert name_them(rahul, aman.id, "Roomie").status_code == 200  # their old messages remain
    assert name_them(aman, rahul.id, "Boss").status_code == 404  # Aman no longer sees the group


def test_a_nickname_stays_when_you_no_longer_share_a_group(rahul, aman, group):
    name_them(rahul, aman.id, "Roomie")
    rahul.call("DELETE", group)
    assert names(rahul) == {aman.id: "Roomie"}
    assert name_them(rahul, aman.id, "Other").status_code == 404


@pytest.mark.parametrize("bad", ["", "   ", "x" * 51])
def test_bad_nicknames_are_refused(rahul, aman, group, bad):
    assert name_them(rahul, aman.id, bad).status_code == 422


def test_must_be_signed_in(client):
    assert client.get("/v1/me/nicknames").status_code == 401
