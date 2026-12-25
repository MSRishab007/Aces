from datetime import UTC, datetime, timedelta
import re

import pytest
from sqlalchemy import select, update

from app.accounts import security
from app.accounts.models import EmailCode, SignInSession, User

PERSON = {"name": " Rahul ", "email": "Rahul@Example.com", "password": "correct horse"}


@pytest.fixture
def api(client, outbox):
    """Short ways to call the three addresses."""

    class Api:
        def sign_up(self, **changes):
            return client.post("/v1/auth/signup", json={**PERSON, **changes})

        def confirm(self, code_id, code, **more):
            return client.post("/v1/auth/confirm-email", json={"code_id": code_id, "code": code, **more})

        def resend(self, code_id):
            return client.post("/v1/auth/resend-code", json={"code_id": code_id})

        def last_code(self):
            return re.search(r"\d{6}", outbox[-1][2])[0]

        def wrong_code(self):
            return f"{(int(self.last_code()) + 1) % 1_000_000:06}"

    return Api()


def go_back(db, **time):
    """Makes every code look older, as if this much time had passed."""
    gap = timedelta(**time)
    db.execute(
        update(EmailCode).values(
            created_at=EmailCode.created_at - gap, expires_at=EmailCode.expires_at - gap
        )
    )
    db.commit()
    db.expire_all()


def make_user(db, email="rahul@example.com"):
    db.add(User(name="Rahul", email=email, password_hash="hash"))
    db.commit()


# ---------- the normal path ----------


def test_sign_up_and_confirm(api, db, outbox):
    reply = api.sign_up()
    assert reply.status_code == 202
    assert list(reply.json()) == ["code_id"]
    assert outbox[0][0] == "rahul@example.com"
    assert db.scalar(select(User)) is None  # no account yet

    reply = api.confirm(reply.json()["code_id"], api.last_code(), device_name="Chrome on Windows")
    assert reply.status_code == 201
    body = reply.json()
    user = db.scalar(select(User))
    assert body["user"] == {"id": str(user.id), "name": "Rahul", "email": "rahul@example.com"}
    assert security.matches(PERSON["password"], user.password_hash)

    session = db.scalar(select(SignInSession))
    assert session.user_id == user.id
    assert session.device_name == "Chrome on Windows"
    assert session.token_hash == security.hash_token(body["token"])
    assert timedelta(days=59) < session.expires_at - datetime.now(UTC) <= timedelta(days=60)


def test_secrets_are_never_saved_as_they_are(api, db):
    api.sign_up()
    row = db.scalar(select(EmailCode))
    saved = " ".join(str(v) for v in vars(row).values())
    assert PERSON["password"] not in saved
    assert api.last_code() not in (row.code_hash, row.name, row.email)
    assert row.code_hash.startswith("$argon2id$")


# ---------- codes ----------


def test_code_works_only_once(api):
    code_id = api.sign_up().json()["code_id"]
    assert api.confirm(code_id, api.last_code()).status_code == 201
    assert api.confirm(code_id, api.last_code()).status_code == 400


def test_code_stops_after_five_wrong_tries(api, db):
    code_id = api.sign_up().json()["code_id"]
    for _ in range(5):
        assert api.confirm(code_id, api.wrong_code()).json()["detail"] == "This code is not correct"
    reply = api.confirm(code_id, api.last_code())  # now even the right code is refused
    assert reply.status_code == 400
    assert "new one" in reply.json()["detail"]
    assert db.scalar(select(User)) is None


def test_code_expires_after_ten_minutes(api, db):
    code_id = api.sign_up().json()["code_id"]
    go_back(db, minutes=10)
    assert api.confirm(code_id, api.last_code()).status_code == 400


def test_code_works_only_with_its_own_sign_up(api, db):
    """A stranger who signs up with your email cannot get you to activate their password."""
    yours = api.sign_up().json()["code_id"]
    go_back(db, minutes=2)
    api.sign_up(password="the stranger's")
    assert api.confirm(yours, api.last_code()).status_code == 400


def test_unknown_code_id(api):
    unknown = "00000000-0000-4000-8000-000000000000"
    assert api.confirm(unknown, "123456").status_code == 400
    assert api.resend(unknown).status_code == 400


# ---------- sending again ----------


def test_resend_replaces_the_old_code(api, db):
    first = api.sign_up().json()["code_id"]
    first_code = api.last_code()
    go_back(db, minutes=2)
    second = api.resend(first).json()["code_id"]
    assert second != first
    assert api.confirm(first, first_code).status_code == 400
    assert api.resend(first).status_code == 400
    assert api.confirm(second, api.last_code()).status_code == 201


def test_resend_works_after_a_code_has_expired(api, db):
    first = api.sign_up().json()["code_id"]
    go_back(db, days=2)
    second = api.resend(first).json()["code_id"]
    assert api.confirm(second, api.last_code()).status_code == 201


def test_wait_a_minute_between_codes(api, db, outbox):
    code_id = api.sign_up().json()["code_id"]
    for reply in (api.sign_up(), api.resend(code_id)):
        assert reply.status_code == 429
        assert 0 < int(reply.headers["Retry-After"]) <= 61
    assert len(outbox) == 1
    go_back(db, seconds=61)
    assert api.sign_up().status_code == 202


def test_five_codes_an_hour(api, db):
    for _ in range(5):
        assert api.sign_up().status_code == 202
        go_back(db, minutes=2)
    assert api.sign_up().status_code == 429
    assert api.sign_up(email="someone@example.com").status_code == 202  # others are not affected
    go_back(db, minutes=52)
    assert api.sign_up().status_code == 202


def test_old_codes_are_deleted(api, db):
    api.sign_up()
    go_back(db, days=2)
    api.sign_up(email="someone@example.com")
    assert db.scalars(select(EmailCode.email)).all() == ["someone@example.com"]


# ---------- an email that already has an account ----------


def test_existing_account_gets_the_same_reply_but_a_different_email(api, db, outbox):
    new = api.sign_up(email="new@example.com")
    make_user(db)
    existing = api.sign_up()
    assert existing.status_code == new.status_code
    assert existing.json().keys() == new.json().keys()
    assert outbox[-1][1] == "You already have an Aces account"
    assert not re.search(r"\d{6}", outbox[-1][2])


def test_account_created_while_a_code_was_waiting(api, db):
    code_id = api.sign_up().json()["code_id"]
    make_user(db)
    assert api.confirm(code_id, api.last_code()).status_code == 400
    assert len(db.scalars(select(User)).all()) == 1


# ---------- what people type ----------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "   "),
        ("name", "x" * 51),
        ("name", "Ra\x00hul"),
        ("email", "not an email"),
        ("email", "राहुल@example.com"),
        ("password", "short"),
        ("password", "x" * 129),
        ("password", "Password123"),
        ("password", "aaaaaaaaaa"),
    ],
)
def test_bad_details_are_refused(api, field, value):
    reply = api.sign_up(**{field: value})
    assert reply.status_code == 422
    assert [p["field"] for p in reply.json()["problems"]] == [field]


def test_errors_never_repeat_the_password(api):
    secret = "my-secret" * 20
    assert "my-secret" not in api.sign_up(password=secret).text


@pytest.mark.parametrize("name", ["राहुल", "O'Brien", "José", "क्‍ष"])
def test_names_in_any_language(api, name):
    code_id = api.sign_up(name=name).json()["code_id"]
    assert api.confirm(code_id, api.last_code()).json()["user"]["name"] == name


def test_spaces_in_a_password_are_kept(api, db):
    code_id = api.sign_up(password="  spaces matter  ").json()["code_id"]
    api.confirm(code_id, api.last_code())
    assert security.matches("  spaces matter  ", db.scalar(select(User)).password_hash)
