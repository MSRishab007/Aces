"""Replies, mentions, tags and reactions."""

from urllib.parse import quote
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.chat import kinds, service
from app.chat.models import Mention, MessageTag, Reaction
from app.chat.words import one_emoji, tags_in
from tests.test_chat import changes, in_list, load, send


def react(someone, message, emoji, method="PUT"):
    return someone.call(method, f"/messages/{message['id']}/reactions/{quote(emoji)}")


def last(someone, group):
    return load(someone, group)["messages"][-1]


def tagged(someone, group, name):
    return someone.call("GET", f"{group}/tags/{quote(name)}")


# ---------- replies ----------


def test_reply(rahul, aman, group):
    question = send(rahul, group, "Dinner?")
    send(aman, group, "Yes", reply_to_id=question["id"])
    assert last(rahul, group)["reply_to"] == {
        "id": question["id"],
        "sender_id": rahul.id,
        "sender_name": "Rahul",
        "sentence": "Dinner?",
    }


def test_reply_follows_the_original(rahul, aman, group):
    question = send(rahul, group, "Diner?")
    send(aman, group, "Yes", reply_to_id=question["id"])
    rahul.call("PATCH", f"/messages/{question['id']}", text="Dinner?")
    assert last(aman, group)["reply_to"]["sentence"] == "Dinner?"
    rahul.call("DELETE", f"/messages/{question['id']}")
    assert last(aman, group)["text"] == "Yes"
    assert last(aman, group)["reply_to"]["sentence"] == "This message was deleted"


def test_reply_shows_only_the_start_of_a_long_message(rahul, group):
    long = send(rahul, group, "x" * 4000)
    reply = send(rahul, group, "Too long", reply_to_id=long["id"])
    assert reply["reply_to"]["sentence"] == "x" * 200


def test_reply_to_a_notice(rahul, group):
    notice = load(rahul, group)["messages"][0]
    reply = send(rahul, group, "Welcome", reply_to_id=notice["id"])
    assert reply["reply_to"]["sentence"] == "Rahul created the group"


def test_cannot_reply_to_a_message_elsewhere(rahul, person, group):
    other = "/groups/" + rahul.call("POST", "/groups", name="Other").json()["id"]
    secret = send(rahul, other, "Secret")
    for message_id in (secret["id"], 999_999_999):
        body = {"text": "Hi", "client_id": str(uuid4()), "reply_to_id": message_id}
        reply = rahul.call("POST", group + "/messages", **body)
        assert reply.status_code == 404


# ---------- mentions ----------


def test_mention(rahul, aman, group):
    message = send(rahul, group, f"<@{aman.id}> are you coming?")
    assert message["mentions"] == [{"user_id": aman.id, "name": "Aman"}]
    assert message["sentence"] == "@Aman are you coming?"
    assert in_list(aman)["unread_mentions"] == 1
    aman.call("PATCH", "/me", name="Aman K")
    assert last(rahul, group)["sentence"] == "@Aman K are you coming?"
    aman.call("PUT", group + "/read", message_id=message["id"])
    assert in_list(aman)["unread_mentions"] == 0


def test_replies_count_as_mentions(rahul, aman, group):
    message = send(aman, group, "Dinner?")
    send(rahul, group, "Yes", reply_to_id=message["id"])
    send(rahul, group, "Hello")
    assert (in_list(aman)["unread"], in_list(aman)["unread_mentions"]) == (2, 1)


def test_mention_everyone(rahul, aman, group, person, db):
    priya = person("Priya")
    code = rahul.call("POST", group + "/invites").json()["code"]
    priya.call("POST", f"/invites/{code}/join")
    message = send(aman, group, "<@everyone> dinner")
    assert message["sentence"] == "@everyone dinner"
    assert [in_list(p)["unread_mentions"] for p in (rahul, aman, priya)] == [1, 0, 1]


def test_mentioning_yourself_is_not_unread(rahul, group, db):
    send(rahul, group, f"<@{rahul.id}>")
    assert db.scalar(select(func.count()).select_from(Mention)) == 0


def test_strangers_names_stay_secret(rahul, group, person):
    priya = person("Priya")
    message = send(rahul, group, f"<@{priya.id}> <@{uuid4()}>")
    assert message["sentence"] == "@Someone @Someone"
    assert {m["name"] for m in message["mentions"]} == {"Someone"}
    assert "Priya" not in str(message)


def test_someone_who_left_keeps_their_name_but_is_not_alerted(rahul, aman, group, db):
    aman.call("POST", group + "/leave")
    assert send(rahul, group, f"<@{aman.id}> bye")["sentence"] == "@Aman bye"
    assert db.scalar(select(func.count()).select_from(Mention)) == 0


def test_editing_changes_mentions_and_tags(rahul, aman, group):
    message = send(rahul, group, f"<@{aman.id}> #Food")
    address = f"/messages/{message['id']}"
    edited = rahul.call("PATCH", address, text="#Drinks").json()
    assert (edited["mentions"], edited["tags"]) == ([], ["Drinks"])
    assert in_list(aman)["unread_mentions"] == 0
    rahul.call("PATCH", address, text="<@everyone>")
    assert in_list(aman)["unread_mentions"] == 1


# ---------- tags ----------


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("Beach #GoaTrip #Food", ["GoaTrip", "Food"]),
        ("#goa #GOA (#Food),#Fun", ["goa", "Food", "Fun"]),
        ("#गोवा और #दिल्ली_2026", ["गोवा", "दिल्ली_2026"]),
        ("we are #1", []),
        ("example.com/#top and example.com/a#b", []),
        ("# Goa #", []),
        ("#Goa!", ["Goa"]),
    ],
)
def test_finding_tags(text, tags):
    assert tags_in(text) == tags


def test_several_tags(rahul, aman, group):
    first = send(rahul, group, "Beach #GoaTrip #Food")
    second = send(aman, group, "Tickets #goatrip")
    assert first["tags"] == ["Food", "GoaTrip"]
    assert second["tags"] == ["GoaTrip"]  # as it was first written
    assert rahul.call("GET", group + "/tags").json() == [
        {"name": "GoaTrip", "count": 2},
        {"name": "Food", "count": 1},
    ]
    assert tagged(aman, group, "GOATRIP").json() == {"messages": [first, second], "has_more": False}


def test_tagged_messages_arrive_in_parts(rahul, group):
    sent = [send(rahul, group, f"{i} #Goa")["id"] for i in range(3)]
    page = rahul.call("GET", f"{group}/tags/goa?limit=2").json()
    assert ([m["id"] for m in page["messages"]], page["has_more"]) == (sent[1:], True)
    page = rahul.call("GET", f"{group}/tags/goa?limit=2&before={sent[1]}").json()
    assert ([m["id"] for m in page["messages"]], page["has_more"]) == (sent[:1], False)


def test_tag_limits(rahul, group):
    for text, allowed in [
        (" ".join(f"#tag{i}" for i in range(10)), 201),
        (" ".join(f"#tag{i}" for i in range(11)), 422),
        ("#" + "x" * 30, 201),
        ("#" + "x" * 31, 422),
        ("#" + "ΐ" * 30, 201),  # becomes three times as long in small letters
    ]:
        reply = rahul.call("POST", group + "/messages", text=text, client_id=str(uuid4()))
        assert reply.status_code == allowed, text


def test_groups_do_not_share_tags(rahul, group, person):
    send(rahul, group, "#Secret")
    other = "/groups/" + rahul.call("POST", "/groups", name="Other").json()["id"]
    assert rahul.call("GET", other + "/tags").json() == []
    assert tagged(rahul, other, "Secret").status_code == 404
    priya = person("Priya")
    assert priya.call("GET", group + "/tags").status_code == 404
    assert tagged(priya, group, "Secret").status_code == 404


# ---------- reactions ----------


def test_react(rahul, aman, group):
    message = send(rahul, group)
    react(aman, message, "👍")
    react(rahul, message, "👍")
    react(rahul, message, "👍")
    result = react(aman, message, "❤").json()  # without the hidden "in colour" mark
    him, her = {"user_id": aman.id, "name": "Aman"}, {"user_id": rahul.id, "name": "Rahul"}
    assert result["reactions"] == [
        {"emoji": "👍", "people": [him, her]},
        {"emoji": "❤️", "people": [him]},
    ]
    react(aman, message, "👍", "DELETE")
    react(aman, message, "👍", "DELETE")
    react(aman, message, "❤️", "DELETE")
    assert last(rahul, group)["reactions"] == [{"emoji": "👍", "people": [her]}]


def test_reactions_are_sent_as_changes_but_are_not_unread(rahul, aman, group):
    message = send(rahul, group)
    aman.call("PUT", group + "/read", message_id=message["id"])
    seen = load(aman, group)["change_number"]
    react(rahul, message, "🎉")
    [change] = changes(aman, group, seen)["messages"]
    assert change["reactions"][0]["emoji"] == "🎉"
    react(rahul, message, "🎉")  # nothing changed, so nothing is sent
    assert changes(aman, group, change["change_number"])["messages"] == []
    assert in_list(aman)["unread"] == 0


@pytest.mark.parametrize("bad", ["a", "1", "👍👍", "👍a", "x" * 50])
def test_a_reaction_is_one_emoji(rahul, group, bad):
    assert react(rahul, send(rahul, group), bad).status_code == 422


@pytest.mark.parametrize("good", ["👍🏽", "🇮🇳", "👨‍👩‍👧", "1️⃣", "🏴󠁧󠁢󠁥󠁮󠁧󠁿"])
def test_long_emoji_fit(rahul, group, good):
    assert react(rahul, send(rahul, group), good).json()["reactions"][0]["emoji"] == one_emoji(good)


def test_at_most_ten_reactions_each(rahul, aman, group):
    message = send(rahul, group)
    codes = [react(rahul, message, e).status_code for e in "😀😁😂😃😄😅😆😇😈😉😊"]
    assert codes == [200] * 10 + [409]
    assert react(aman, message, "😊").status_code == 200


def test_outsiders_cannot_react(rahul, group, person):
    priya, message = person("Priya"), send(rahul, group)
    assert react(priya, message, "👍").status_code == 404
    assert react(priya, message, "👍", "DELETE").status_code == 404


def test_deleting_a_message_removes_everything_about_it(rahul, aman, group, db):
    message = send(rahul, group, f"<@{aman.id}> #Secret")
    react(aman, message, "👍")
    rahul.call("DELETE", f"/messages/{message['id']}")
    gone = last(aman, group)
    assert (gone["mentions"], gone["tags"], gone["reactions"]) == ([], [], [])
    assert aman.call("GET", group + "/tags").json() == []
    assert in_list(aman)["unread_mentions"] == 0
    for table in (Mention, MessageTag, Reaction):
        assert db.scalar(select(func.count()).select_from(table)) == 0
    assert react(aman, message, "👍").status_code == 409


# ---------- cards from other modules ----------


def test_a_card_can_change_and_have_tags_replies_and_reactions(rahul, aman, group, db, monkeypatch):
    """What Photos will do while 40 photos upload."""
    monkeypatch.setattr(kinds, "_kinds", dict(kinds._kinds))
    kinds.add_kind("photos", lambda m, name: f"{name(m.sender_id)} added {m.data['count']} photos")
    group_id, album = group.split("/")[-1], uuid4()
    service.post(db, group_id, "photos", rahul.id, linked_id=album, data={"count": 12}, tags=["Goa"])
    db.commit()
    card = last(aman, group)
    assert (card["sentence"], card["tags"]) == ("Rahul added 12 photos", ["Goa"])
    react(aman, card, "😍")
    send(aman, group, "Lovely", reply_to_id=card["id"])
    assert in_list(rahul)["unread_mentions"] == 1

    seen = load(aman, group)["change_number"]
    service.card_changed(db, group_id, album, data={"count": 40}, tags=["Goa", "Beach"])
    db.commit()
    [card] = changes(aman, group, seen)["messages"]
    assert (card["sentence"], card["tags"]) == ("Rahul added 40 photos", ["Beach", "Goa"])
    assert card["reactions"][0]["emoji"] == "😍"
    assert last(aman, group)["reply_to"]["sentence"] == "Rahul added 40 photos"


# ---------- seen and notifications ----------


def test_who_has_seen_what(rahul, aman, group, person):
    old = send(rahul, group, "Before Priya")
    code = rahul.call("POST", group + "/invites").json()["code"]
    priya = person("Priya")
    priya.call("POST", f"/invites/{code}/join")
    new = send(rahul, group, "After Priya")
    for someone in (aman, priya):
        someone.call("PUT", group + "/read", message_id=new["id"])

    def seen_by(message):
        people = rahul.call("GET", group + "/read").json()
        return {p["user_id"] for p in people if p["after_id"] < message["id"] <= p["up_to_id"]}

    assert seen_by(old) == {aman.id}  # Priya joined later
    assert seen_by(new) == {aman.id, priya.id}
    priya.call("POST", group + "/leave")
    assert seen_by(new) == {aman.id}


def test_choosing_notifications(rahul, aman, group):
    assert in_list(aman)["notifications"] == "all"
    message = send(rahul, group)
    reply = aman.call("PUT", group + "/notifications", notifications="mentions")
    assert reply.status_code == 204
    aman.call("PUT", group + "/read", message_id=message["id"])
    assert in_list(aman)["notifications"] == "mentions"
    assert in_list(rahul)["notifications"] == "all"
    assert aman.call("PUT", group + "/notifications", notifications="loud").status_code == 422


def test_outsiders_cannot_see_who_has_read(rahul, group, person):
    priya = person("Priya")
    assert priya.call("GET", group + "/read").status_code == 404
    assert priya.call("PUT", group + "/notifications", notifications="none").status_code == 404
