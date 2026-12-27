from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, update

from app.chat import kinds, service
from app.chat.models import Message


@pytest.fixture
def rahul(person):
    return person("Rahul")


@pytest.fixture
def aman(person):
    return person("Aman")


@pytest.fixture
def group(rahul, aman):
    """Rahul's group, with Aman in it."""
    group = "/groups/" + rahul.call("POST", "/groups", name="Friends").json()["id"]
    code = rahul.call("POST", group + "/invites").json()["code"]
    aman.call("POST", f"/invites/{code}/join")
    return group


def send(someone, group, text="Hello", client_id=None):
    reply = someone.call("POST", group + "/messages", text=text, client_id=str(client_id or uuid4()))
    assert reply.status_code == 201, reply.text
    return reply.json()


def load(someone, group, query=""):
    return someone.call("GET", f"{group}/messages{query}").json()


def changes(someone, group, since):
    return someone.call("GET", f"{group}/changes?since={since}").json()


def sentences(someone, group):
    return [m["sentence"] for m in load(someone, group)["messages"]]


def in_list(someone):
    [group] = someone.call("GET", "/groups").json()
    return group


# ---------- sending and loading ----------


def test_send_and_load(rahul, aman, group):
    sent = send(rahul, group, "  Dinner?\nAt 8  ")
    assert (sent["kind"], sent["text"], sent["sender_name"]) == ("text", "Dinner?\nAt 8", "Rahul")
    assert sent["sender_id"] == rahul.id
    assert load(aman, group)["messages"][-1] == sent


def test_sending_again_saves_it_only_once(rahul, group):
    client_id = uuid4()
    first, again = send(rahul, group, "Hi", client_id), send(rahul, group, "Hi", client_id)
    assert first == again
    assert sentences(rahul, group).count("Hi") == 1


def test_same_client_id_from_two_people_is_fine(rahul, aman, group):
    client_id = uuid4()
    assert send(rahul, group, "Hi", client_id)["id"] != send(aman, group, "Hi", client_id)["id"]


def test_same_client_id_in_another_group_is_refused(rahul, group):
    client_id = uuid4()
    send(rahul, group, "Hi", client_id)
    other = "/groups/" + rahul.call("POST", "/groups", name="Other").json()["id"]
    reply = rahul.call("POST", other + "/messages", text="Hi", client_id=str(client_id))
    assert reply.status_code == 409


@pytest.mark.parametrize("text", ["", "  \n ", "x" * 4001, "a\x00b"])
def test_bad_text_is_refused(rahul, group, text):
    reply = rahul.call("POST", group + "/messages", text=text, client_id=str(uuid4()))
    assert reply.status_code == 422


def test_people_cannot_send_cards_or_notices(rahul, group):
    body = {"text": "Rahul paid 500", "client_id": str(uuid4()), "kind": "expense", "data": {"x": 1}}
    message = rahul.call("POST", group + "/messages", **body).json()
    assert (message["kind"], message["data"]) == ("text", {})


def test_scrolling_up(rahul, group):
    for i in range(5):
        send(rahul, group, str(i))
    page = load(rahul, group, "?limit=2")
    assert [m["text"] for m in page["messages"]] == ["3", "4"]
    assert page["has_more"]
    page = load(rahul, group, f"?limit=3&before={page['messages'][0]['id']}")
    assert [m["text"] for m in page["messages"]] == ["0", "1", "2"]
    page = load(rahul, group, f"?before={page['messages'][0]['id']}")
    assert [m["kind"] for m in page["messages"]] == ["notice", "notice"]
    assert not page["has_more"]


# ---------- editing and deleting ----------


def test_edit(rahul, aman, group):
    message = send(rahul, group, "Diner?")
    edited = rahul.call("PATCH", f"/messages/{message['id']}", text="Dinner?").json()
    assert edited["text"] == "Dinner?"
    assert edited["edited_at"]
    assert load(aman, group)["messages"][-1] == edited


def test_edit_to_the_same_text_changes_nothing(rahul, group):
    message = send(rahul, group)
    assert rahul.call("PATCH", f"/messages/{message['id']}", text="Hello").json() == message


def test_edit_limits(rahul, aman, group, db):
    message = f"/messages/{send(aman, group)['id']}"
    assert rahul.call("PATCH", message, text="x").status_code == 403  # not even an admin
    db.execute(update(Message).values(created_at=Message.created_at - timedelta(minutes=15)))
    db.commit()
    assert aman.call("PATCH", message, text="x").status_code == 409
    assert aman.call("DELETE", message).status_code == 204  # deleting has no time limit
    assert aman.call("PATCH", message, text="x").status_code == 409


def test_delete_really_removes_the_text(rahul, aman, group, db):
    message = send(aman, group, "A secret")
    assert aman.call("DELETE", f"/messages/{message['id']}").status_code == 204
    assert aman.call("DELETE", f"/messages/{message['id']}").status_code == 204
    last = load(rahul, group)["messages"][-1]
    assert (last["text"], last["sentence"]) == (None, "This message was deleted")
    assert db.scalar(select(Message.text).where(Message.id == message["id"])) is None


def test_admins_can_delete_anyones_message_but_members_cannot(rahul, aman, group):
    hers, his = send(rahul, group)["id"], send(aman, group)["id"]
    assert aman.call("DELETE", f"/messages/{hers}").status_code == 403
    assert rahul.call("DELETE", f"/messages/{his}").status_code == 204


def test_notices_cannot_be_changed(rahul, group):
    notice = load(rahul, group)["messages"][0]["id"]
    assert rahul.call("PATCH", f"/messages/{notice}", text="x").status_code == 403
    assert rahul.call("DELETE", f"/messages/{notice}").status_code == 403


# ---------- catching up after being offline ----------


def test_changes_include_edits_and_deletions_of_old_messages(rahul, aman, group):
    old, gone = send(rahul, group, "old"), send(rahul, group, "gone")
    seen = load(aman, group)["change_number"]
    assert changes(aman, group, seen) == {"messages": [], "has_more": False, "change_number": seen}

    rahul.call("PATCH", f"/messages/{old['id']}", text="edited")
    new = send(rahul, group, "new")
    rahul.call("DELETE", f"/messages/{gone['id']}")
    missed = changes(aman, group, seen)
    assert [(m["id"], m["text"]) for m in missed["messages"]] == [
        (old["id"], "edited"),
        (new["id"], "new"),
        (gone["id"], None),
    ]
    assert changes(aman, group, missed["change_number"])["messages"] == []


def test_many_changes_arrive_in_parts(rahul, group, monkeypatch):
    monkeypatch.setattr(service, "CHANGES_AT_ONCE", 2)
    for i in range(3):
        send(rahul, group, str(i))
    since, got = 0, []
    while True:
        part = changes(rahul, group, since)
        got += [m["sentence"] for m in part["messages"]]
        since = part["change_number"]
        if not part["has_more"]:
            break
    assert got == sentences(rahul, group)
    assert len(got) == 5


# ---------- unread and the group list ----------


def test_unread_and_last_message(rahul, aman, group):
    assert in_list(aman)["unread"] == 0
    send(rahul, group, "one")
    last = send(rahul, group, "two")
    assert in_list(aman)["unread"] == 2
    assert in_list(aman)["last_message"] == last
    assert in_list(rahul)["unread"] == 0  # your own messages are not unread

    assert aman.call("PUT", group + "/read", message_id=last["id"]).status_code == 204
    assert in_list(aman)["unread"] == 0
    aman.call("PUT", group + "/read", message_id=last["id"] - 1)  # an older request arrives late
    assert in_list(aman)["unread"] == 0


def test_notices_and_deleted_messages_are_not_unread(rahul, aman, group):
    message = send(rahul, group)
    rahul.call("DELETE", f"/messages/{message['id']}")
    rahul.call("PATCH", group, name="Best Friends")
    assert in_list(aman)["unread"] == 0
    assert in_list(aman)["last_message"]["sentence"] == "Rahul changed the group name to Best Friends"


def test_new_member_sees_old_messages_but_they_are_not_unread(rahul, group, person):
    send(rahul, group, "Before Priya")
    code = rahul.call("POST", group + "/invites").json()["code"]
    priya = person("Priya")
    priya.call("POST", f"/invites/{code}/join")
    assert "Before Priya" in sentences(priya, group)
    assert in_list(priya)["unread"] == 0


def test_unread_stops_at_a_hundred(rahul, aman, group, db):
    rows = [
        {"group_id": group.split("/")[-1], "sender_id": rahul.id, "kind": "text", "text": "x", "change_number": n}
        for n in range(1000, 1120)
    ]
    db.execute(insert(Message), rows)
    db.commit()
    assert in_list(aman)["unread"] == 100


def test_group_with_the_latest_message_comes_first(rahul, group):
    other = "/groups/" + rahul.call("POST", "/groups", name="Other").json()["id"]
    names = lambda: [g["name"] for g in rahul.call("GET", "/groups").json()]  # noqa: E731
    assert names() == ["Other", "Friends"]
    send(rahul, group)
    assert names() == ["Friends", "Other"]
    send(rahul, other)
    assert names() == ["Other", "Friends"]


# ---------- notices ----------


def test_notices(rahul, aman, group):
    rahul.call("PATCH", group, name="Best Friends")
    rahul.call("PATCH", group, name="Best Friends")  # no change, so no second notice
    rahul.call("PUT", group + "/modules/money", on=False)
    rahul.call("PUT", group + "/modules/money", on=False)
    rahul.call("PUT", group + "/modules/money", on=True)
    code = rahul.call("POST", group + "/invites").json()["code"]
    aman.call("POST", group + "/leave")
    aman.call("POST", f"/invites/{code}/join")
    aman.call("POST", f"/invites/{code}/join")
    rahul.call("DELETE", f"{group}/members/{aman.id}")
    assert sentences(rahul, group) == [
        "Rahul created the group",
        "Aman joined",
        "Rahul changed the group name to Best Friends",
        "Rahul switched off Money",
        "Rahul switched on Money",
        "Aman left",
        "Aman joined",
        "Rahul removed Aman",
    ]


def test_notices_use_the_current_name(rahul, group):
    rahul.call("PATCH", "/me", name="Rahul S")
    assert sentences(rahul, group)[0] == "Rahul S created the group"


# ---------- future kinds ----------


def test_a_new_kind_needs_only_a_sentence(rahul, group, db, monkeypatch):
    """What the Polls module will do one day."""
    monkeypatch.setattr(kinds, "_kinds", dict(kinds._kinds))
    kinds.add_kind("poll", lambda message, name: f"{name(message.sender_id)} started a poll")
    poll_id = uuid4()
    service.post(db, group.split("/")[-1], "poll", sender_id=rahul.id, linked_id=poll_id, data={"options": 3})
    db.commit()
    card = load(rahul, group)["messages"][-1]
    assert (card["kind"], card["linked_id"], card["data"]) == ("poll", str(poll_id), {"options": 3})
    assert card["sentence"] == "Rahul started a poll"


def test_an_unknown_kind_does_not_break_the_chat(rahul, group, db):
    service.post(db, group.split("/")[-1], "from_the_future")
    db.commit()
    assert load(rahul, group)["messages"][-1]["sentence"] == "Update Aces to see this"
    assert in_list(rahul)["last_message"]["kind"] == "from_the_future"


# ---------- who may do this ----------


def test_outsiders_see_nothing(rahul, group, person):
    priya, message = person("Priya"), send(rahul, group)["id"]
    for method, address, body in [
        ("GET", f"{group}/messages", {}),
        ("GET", f"{group}/changes?since=0", {}),
        ("POST", f"{group}/messages", {"text": "Hi", "client_id": str(uuid4())}),
        ("PUT", f"{group}/read", {"message_id": message}),
        ("PATCH", f"/messages/{message}", {"text": "Hi"}),
        ("DELETE", f"/messages/{message}", {}),
    ]:
        assert priya.call(method, address, **body).status_code == 404, address


def test_people_who_left_lose_access(rahul, aman, group):
    message = send(aman, group)["id"]
    aman.call("POST", group + "/leave")
    assert aman.call("GET", f"{group}/messages").status_code == 404
    reply = aman.call("DELETE", f"/messages/{message}")
    missing = aman.call("DELETE", "/messages/999999999")
    assert reply.status_code == missing.status_code == 404
    assert reply.json() == missing.json()


def test_cannot_mark_another_groups_message_as_read(rahul, group):
    other = "/groups/" + rahul.call("POST", "/groups", name="Other").json()["id"]
    message = send(rahul, other)["id"]
    assert rahul.call("PUT", group + "/read", message_id=message).status_code == 404


@pytest.mark.parametrize("number", ["-1", "9223372036854775808", "abc"])
def test_silly_numbers_are_refused(rahul, group, number):
    assert rahul.call("GET", f"{group}/changes?since={number}").status_code == 422
    assert rahul.call("DELETE", f"/messages/{number}").status_code == 422
