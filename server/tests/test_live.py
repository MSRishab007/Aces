"""Live chat, from one phone to another.

Live news is sent by other threads after a change is really saved. So unlike all other
tests, these save to aces_test, and remove what they saved at the end.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, select, text
from starlette.websockets import WebSocketDisconnect

from app.accounts import security
from app.accounts.models import SignInSession, User
from app.chat.models import NOTICE
from app.database import new_session
from app.groups.models import Group
from app.live import news
from app.live.hub import MOST_WAITING, SIGNED_OUT, TOO_SLOW, Connection
from app.main import app


class Phone:
    """A live connection. Waits at most 30 seconds, so a missing message can't hang the tests."""

    def __init__(self, socket):
        self.socket = socket
        self.wait = ThreadPoolExecutor(1)

    def next(self):
        return self.wait.submit(self.socket.receive_json).result(timeout=30)

    def until(self, kind):
        while (update := self.next())["type"] != kind:
            pass
        return update


class RealPerson:
    def __init__(self, client, name):
        self.client, self.name = client, name
        self.token, token_hash = security.new_token()
        with new_session() as db:
            user = User(name=name, email=f"{uuid4().hex}@example.com", password_hash="unused")
            db.add(user)
            db.flush()
            soon = datetime.now(UTC) + timedelta(days=1)
            db.add(SignInSession(user_id=user.id, token_hash=token_hash, expires_at=soon))
            db.commit()
            self.id = str(user.id)

    def call(self, method, address, **body):
        headers = {"Authorization": f"Bearer {self.token}"}
        reply = self.client.request(method, "/v1" + address, headers=headers, json=body or None)
        assert reply.status_code < 300, reply.text
        return reply.json() if reply.content else None

    def send(self, group, words):
        return self.call("POST", group + "/messages", text=words, client_id=str(uuid4()))

    @contextmanager
    def phone(self):
        with self.client.websocket_connect("/v1/live") as socket:
            socket.send_json({"token": self.token})
            phone = Phone(socket)
            assert phone.next() == {"type": "ready"}
            yield phone


@pytest.fixture(scope="module")
def client(database):
    with TestClient(app) as running:
        yield running


@pytest.fixture
def real(client):
    """real("Rahul") is like person("Rahul"), but really saved."""
    people = []

    def create(name):
        people.append(RealPerson(client, name))
        return people[-1]

    yield create
    ids = [UUID(p.id) for p in people]
    with new_session() as db:
        db.execute(delete(Group).where(Group.created_by.in_(ids)))
        db.execute(delete(User).where(User.id.in_(ids)))
        db.commit()


@pytest.fixture
def rahul(real):
    return real("Rahul")


@pytest.fixture
def aman(real):
    return real("Aman")


@pytest.fixture
def group(rahul, aman):
    group = "/groups/" + rahul.call("POST", "/groups", name="Friends")["id"]
    code = rahul.call("POST", group + "/invites")["code"]
    aman.call("POST", f"/invites/{code}/join")
    return group


def group_id(group):
    return group.split("/")[-1]


# ---------- messages ----------


def test_messages_arrive_live(rahul, aman, group):
    with rahul.phone() as his, aman.phone() as hers:
        sent = rahul.send(group, "Dinner? #Food")
        got = hers.next()
        assert got == {
            "type": "messages",
            "group_id": group_id(group),
            "since": sent["change_number"] - 1,
            "change_number": sent["change_number"],
            "messages": [sent],
        }
        assert his.next() == got  # for the sender's other devices

        message = f"/messages/{sent['id']}"
        rahul.call("PATCH", message, text="Lunch?")
        assert hers.next()["messages"][0]["text"] == "Lunch?"
        aman.call("PUT", message + "/reactions/%F0%9F%91%8D")
        assert hers.next()["messages"][0]["reactions"][0]["emoji"] == "👍"
        rahul.call("DELETE", message)
        assert hers.next()["messages"][0]["text"] is None


def test_updates_follow_each_other_without_gaps(rahul, aman, group):
    with aman.phone() as phone:
        with ThreadPoolExecutor(4) as many:
            sent = list(many.map(lambda i: rahul.send(group, str(i)), range(12)))
        got, number = [], min(m["change_number"] for m in sent) - 1
        while len(got) < 12:
            update = phone.next()
            assert update["since"] == number
            number = update["change_number"]
            got += [m["id"] for m in update["messages"]]
        assert got == sorted(m["id"] for m in sent)


def test_only_members_get_messages(rahul, aman, group, real):
    priya = real("Priya")
    mine = "/groups/" + priya.call("POST", "/groups", name="Mine")["id"]
    with priya.phone() as phone, aman.phone() as member:
        rahul.send(group, "Secret")
        assert member.next()["messages"][0]["text"] == "Secret"
        priya.send(mine, "Hello me")
        assert phone.next()["messages"][0]["text"] == "Hello me"


# ---------- people coming and going ----------


def test_removed_person_is_told_and_gets_nothing_more(rahul, aman, group):
    with rahul.phone() as his, aman.phone() as hers:
        rahul.call("DELETE", f"{group}/members/{aman.id}")
        assert hers.next() == {"type": "group", "group_id": group_id(group)}
        rahul.send(group, "He has gone")
        his.until("group")
        assert his.next()["messages"][0]["text"] == "He has gone"
        other = "/groups/" + aman.call("POST", "/groups", name="Other")["id"]
        assert hers.next()["group_id"] == group_id(other)


def test_joining_and_group_changes(rahul, aman, group, real):
    priya = real("Priya")
    code = rahul.call("POST", group + "/invites")["code"]
    with aman.phone() as phone, priya.phone() as new:
        priya.call("POST", f"/invites/{code}/join")
        for each in (phone, new):
            [notice] = each.next()["messages"]
            assert (notice["kind"], notice["sentence"]) == (NOTICE, "Priya joined")
            assert each.next()["type"] == "group"
        rahul.call("PATCH", f"{group}/members/{aman.id}", role="admin")
        assert phone.next()["type"] == "group"
        rahul.call("DELETE", group)
        assert phone.next()["type"] == "group"


# ---------- seen and typing ----------


def test_seen(rahul, aman, group):
    message = rahul.send(group, "Hi")
    with rahul.phone() as phone:
        aman.call("PUT", group + "/read", message_id=message["id"])
        assert phone.next() == {
            "type": "read",
            "group_id": group_id(group),
            "user_id": aman.id,
            "message_id": message["id"],
        }


def test_typing(rahul, aman, group, real):
    priya = real("Priya")
    with rahul.phone() as his, aman.phone() as hers, priya.phone() as outsider:
        typing = {"type": "typing", "group_id": group_id(group)}
        outsider.socket.send_json(typing)  # ignored, as Priya isn't in the group
        hers.socket.send_text("not json")
        hers.socket.send_json({"type": "from the future"})
        hers.socket.send_json(typing)
        assert his.next() == {**typing, "user_id": aman.id}
        rahul.send(group, "Hi")
        assert hers.next()["type"] == "messages"  # not told about their own typing


# ---------- signing in and out ----------


@pytest.mark.parametrize("first", ['{"token": "wrong"}', "hello", '{"type": "typing"}'])
def test_must_sign_in_first(client, first):
    with client.websocket_connect("/v1/live") as socket:
        socket.send_text(first)
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == SIGNED_OUT


def test_signed_out_device_gets_nothing_more(rahul, aman, group, client):
    with rahul.phone() as his, aman.phone() as hers:
        with new_session() as db:
            db.execute(delete(SignInSession).where(SignInSession.user_id == UUID(aman.id)))
            db.commit()
        rahul.send(group, "Secret")
        assert his.next()["messages"][0]["text"] == "Secret"
        # Close it as the check every 15 minutes would. Nothing came before that.
        hub = app.state.hub
        [[connection]] = [c for c in hub._connections.values() if str(c[0].user_id) == aman.id]
        client.portal.call(connection.close, SIGNED_OUT)
        with pytest.raises(WebSocketDisconnect) as closed:
            hers.next()
        assert closed.value.code == SIGNED_OUT


def test_a_phone_that_cannot_keep_up_is_closed(client):
    async def fill():
        connection = Connection(uuid4(), uuid4())
        for _ in range(MOST_WAITING):
            connection.send("x")
        before = connection.closing.done()
        connection.send("one too many")
        return before, connection.closing.result()

    assert client.portal.call(fill) == (False, TOO_SLOW)


# ---------- only after saving ----------


def test_news_waits_until_the_change_is_saved(database, monkeypatch):
    told = []
    monkeypatch.setattr(news, "pass_on", told.append)
    group = uuid4()
    with new_session() as db:
        db.execute(text("select 1"))
        news.chat_changed(db, group, 5)
        with db.begin_nested():
            news.chat_changed(db, group, 6)
        assert told == []
        db.commit()
        assert [(n.first_change, n.last_change) for n in told] == [(5, 6)]

        db.execute(text("select 1"))
        news.chat_changed(db, group, 7)
        db.rollback()
        db.execute(select(1))
        db.commit()
        assert len(told) == 1
